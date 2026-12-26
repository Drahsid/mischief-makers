#! /usr/bin/env python3

import argparse
import os
import platform
import shutil
import sys
import subprocess
from pathlib import Path
from typing import Dict, List, Set

import ninja_syntax
import requests
import splat.scripts.split as split
from splat.segtypes.common.codesubsegment import CommonSegCodeSubsegment
from splat.segtypes.linker_entry import LinkerEntry
from splat.segtypes.n64.rsp import N64SegRsp
from splat.util import options as splat_options, symbols
from tools import trouble_asset_tool

ROOT = Path(__file__).parent.relative_to(os.getcwd())
TOOLS_DIR = ROOT / "tools"
PYTHON = sys.executable

BASENAME = "mischiefmakers"
GAME_VERSION = "us1"

# TODO: Not this
def split_as_asmtu_file_with_dot_siblings(self, out_path):
    out_path.parent.mkdir(parents=True, exist_ok=True)

    self.print_file_boundaries()

    with open(out_path, "w", encoding="utf-8", newline="\n") as asm_file:
        for line in self.get_asm_file_header():
            asm_file.write(line + "\n")

        if self.spim_section is not None:
            asm_file.write(self.spim_section.disassemble())

        emitted_sections = {self.get_linker_section_linksection()}
        for section in self.section_order:
            if section in emitted_sections:
                continue

            sibling = self.siblings.get(section)
            if asmtu_should_emit_sibling(self, sibling):
                asm_file.write("\n")
                asm_file.write(f"{sibling.get_section_asm_line()}\n\n")
                asm_file.write(sibling.spim_section.disassemble())
                emitted_sections.add(section)

        for section, sibling in self.siblings.items():
            if section in emitted_sections:
                continue

            if asmtu_should_emit_sibling(self, sibling):
                asm_file.write("\n")
                asm_file.write(f"{sibling.get_section_asm_line()}\n\n")
                asm_file.write(sibling.spim_section.disassemble())
                emitted_sections.add(section)


def asmtu_should_emit_sibling(parent, sibling):
    if not isinstance(sibling, CommonSegCodeSubsegment):
        return False

    if sibling.spim_section is None:
        return False

    if parent.type == "asmtu" and sibling.type.startswith("."):
        return True

    return (not sibling.should_self_split()) or splat_options.opts.make_full_disasm_for_code


CommonSegCodeSubsegment.split_as_asmtu_file = split_as_asmtu_file_with_dot_siblings
N64SegRsp.split_as_asm_file = split_as_asmtu_file_with_dot_siblings

def preferred_tool(programs: List[str]) -> str:
    """determine which if any executable is available in PATH"""
    for prog in programs:
        for path in os.environ.get("PATH", "").split(os.pathsep):
            fpath = Path(path) / prog
            if fpath.is_file() and os.access(fpath, os.X_OK):
                return prog
    return ""

YAML_FILE = f"versions/{GAME_VERSION}/{BASENAME}.yaml"
TROUBLE_ASSETS_YAML_FILE = f"versions/{GAME_VERSION}/trouble_assets.yaml"
LD_PATH = f"versions/{GAME_VERSION}/{BASENAME}.ld"
MAP_PATH = f"build/{BASENAME}.map"
ELF_PATH = f"build/{BASENAME}.elf"
Z64_PATH = f"build/{BASENAME}.z64"
OK_PATH = f"build/{BASENAME}.ok"

GAME_VERSION_DEFINE = f"-DGAME_VERSION=GAME_VERSION_{GAME_VERSION.upper()}"

IDO_DEFS = f"-D_LANGUAGE_C $defs -DF3D_GBI {GAME_VERSION_DEFINE} -DBUILD_VERSION=VERSION_H"
COMMON_INCLUDES = "-I include -I src -I ultralib/include -I ultralib/include/PR -I ultralib/src"

CROSS_AS = preferred_tool(["mips-linux-gnu-as", "mips64-linux-gnu-as", "mips64-elf-as"])
CROSS = CROSS_AS.removesuffix("as")
CROSS_LD = f"{CROSS}ld"
CROSS_ELFEDIT = f"{CROSS}elfedit"
CROSS_OBJCOPY = f"{CROSS}objcopy"
CPP = preferred_tool([f"{CROSS}cpp", "clang", "cpp"])
CPP_FLAGS = "-E -P -x c" if CPP == "clang" else "-P"
AS_FLAGS = f"{COMMON_INCLUDES} -EB -mtune=vr4300 -march=vr4300 -mabi=32"
OPT_FLAGS = "-O2"
MIPS_FLAGS = "-mips1 -32"

IDO_VER = "5.3"
IDO_CC = TOOLS_DIR / f"ido{IDO_VER}" / "cc"

EXE_SUFFIX = ".exe" if sys.platform == "win32" else ""
RSP_AS_PATH = TOOLS_DIR / "rsp-binutils" / f"rsp-as{EXE_SUFFIX}"

O32_TOOL = ROOT / "ultralib/tools/set_o32abi_bit.py"
ASM_PROCESSOR_PRELUDE = "include/asm_processor_prelude.inc"
GAME_WARNING_SUPPRESSIONS = "-woff 649,838"


def remove_file(fpath: str | os.PathLike, verbose: bool = False):
    if os.path.exists(fpath):
        if verbose:
            print(f"Deleting {fpath}")
        os.remove(fpath)


def remove_path(path: Path, verbose: bool = False):
    if verbose:
        print(f"Deleting {path}")

    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink()


def remove_assets(preserve_generated: bool = False, verbose: bool = False):
    assets_path = Path("assets")
    generated_path = assets_path / "generated"

    if not assets_path.exists():
        return

    if preserve_generated and generated_path.exists():
        for path in assets_path.iterdir():
            if path == generated_path:
                continue

            remove_path(path, verbose)
        return

    remove_path(assets_path, verbose)

def clean(verbose: bool = False):
    files = [
        f"versions/{GAME_VERSION}/.splache",
    ]
    for f in files:
        remove_file(f, verbose)

    shutil.rmtree("asm", ignore_errors=True)
    remove_assets(preserve_generated=True, verbose=verbose)
    shutil.rmtree("build", ignore_errors=True)

def fullclean(verbose: bool = False):
    files = [
        ".ninja.log",
        "build.ninja",
        "permuter_settings.toml",
        f"versions/{GAME_VERSION}/{BASENAME}.d",
        f"versions/{GAME_VERSION}/{BASENAME}.ld",
        f"versions/{GAME_VERSION}/undefined_funcs_auto.txt",
        f"versions/{GAME_VERSION}/undefined_syms_auto.txt",
    ]
    for f in files:
        remove_file(f, verbose)
    clean(verbose)
    remove_assets(preserve_generated=False, verbose=verbose)


def download_tool(url: str, path: Path):
    print(f"Downloading {url}")
    response = requests.get(url, timeout=120)
    response.raise_for_status()
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(response.content)


def obtain_ido_recomp(version: str, ido_os: str):
    IDO_RECOMP_VERSION = "v1.5"
    ido_tar_name = f"ido-{version}-recomp-{ido_os}.tar.gz"
    url = f"https://github.com/decompals/ido-static-recomp/releases/download/{IDO_RECOMP_VERSION}/{ido_tar_name}"
    target_path = TOOLS_DIR / ido_tar_name
    download_tool(url, target_path)

    download_dir = TOOLS_DIR / f"ido{version}"
    if download_dir.exists():
        shutil.rmtree(download_dir)

    shutil.unpack_archive(target_path, download_dir)
    os.remove(target_path)


def setup():
    system = {"darwin": "macos", "linux": "linux", "win32": "windows"}.get(sys.platform)
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    if not system or arch not in ("x86_64", "arm64"):
        sys.exit(f"Unsupported platform {sys.platform} {machine}")

    ido_os = "linux-arm" if system == "linux" and arch == "arm64" else system
    rsp_arch = "x86_64" if system == "windows" else arch
    obtain_ido_recomp(IDO_VER, ido_os)

    name = f"rsp-as-{system}-{rsp_arch}{EXE_SUFFIX}"
    download_tool(f"https://github.com/Drahsid/binutils-rsp/releases/download/v1.0-2.42.50.20240704/{name}", RSP_AS_PATH)
    RSP_AS_PATH.chmod(0o755)
    print("Setup complete!")


def write_permuter_settings():
    with open("permuter_settings.toml", "w") as f:
        f.write(
            f"""build_system = "ninja"
compiler_type = "ido"

[preserve_macros]
"g[DS]P.*" = "void"
"gs[DS]P.*" = "void"
"G_IM_SIZ_.*" = "int"
"G_[AC]C.*" = "int"
ABS = "int"
ABS_ALT = "int"
SQ = "int"
ARRAY_COUNT = "int"
ARRAY_COUNTU = "int"
CLAMP = "int"
NULL = "int"

[decompme.compilers]
"{IDO_CC}" = "ido{IDO_VER}"
"""
        )


def generated_asset_references_exist(path: Path, seen: set[Path] | None = None) -> bool:
    if seen is None:
        seen = set()
    if path in seen:
        return True
    seen.add(path)

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith('#include "'):
            include_path = line.split('"', 2)[1]
            candidates = [path.parent / include_path]
        elif line.startswith('.include "') or line.startswith('.incbin "'):
            include_path = line.split('"', 2)[1]
            candidates = [Path(include_path), path.parent / include_path]
        else:
            continue

        resolved_path = next(
            (candidate for candidate in candidates if candidate.exists()),
            None,
        )
        if resolved_path is None:
            return False

        if resolved_path.suffix in (
            ".h",
            ".s",
        ) and not generated_asset_references_exist(resolved_path, seen):
            return False

    return True


def trouble_asset_output_paths(config: Dict, generated_root: Path):
    for pool in config.get("rle_pools", []):
        generated_dir = generated_root / pool["segment"]
        yield generated_dir / "rle.h"
        yield generated_dir / "rle.inc.s"

    for group in config.get("assets", []):
        generated_dir = generated_root / group["segment"]
        yield generated_dir / f"{group['name']}.h"
        yield generated_dir / f"{group['name']}.inc.s"


def trouble_asset_headers_exist(config_path: Path, generated_root: Path = Path("assets/generated")) -> bool:
    config = trouble_asset_tool.load_yaml(config_path)

    for path in trouble_asset_output_paths(config, generated_root):
        if not path.exists():
            return False
        if not generated_asset_references_exist(path):
            return False

    return True


def generate_trouble_asset_headers():
    config_path = Path(TROUBLE_ASSETS_YAML_FILE)

    if not config_path.exists():
        print(f"warning: {config_path} missing; skipping asset generation")
        return

    if trouble_asset_headers_exist(config_path):
        return

    trouble_asset_tool.generate_headers_from_yaml(
        config_path,
        Path(f"baserom.{GAME_VERSION}.z64"),
    )


def build_rsp(ninja: ninja_syntax.Writer, obj: Path):
    config = Path(YAML_FILE).parent / "rsp" / f"{obj.stem}.yaml"
    symbols.reset_symbols()
    split.main([config], modes=["all"], verbose=False, use_cache=False)

    objects = []
    for entry in split.linker_writer.entries:
        if isinstance(entry.segment, N64SegRsp):
            output = str(entry.object_path)
            ninja.build(output, "rsp", str(entry.src_paths[0]), implicit=str(RSP_AS_PATH))
            objects.append(output)

    elf = str(obj.with_suffix(".elf"))
    ninja.build(elf, "rsp_ld", str(splat_options.opts.ld_script_path), implicit=objects)
    ninja.build(str(obj), "rsp_obj", ["tools/rsp.ld", elf], variables={"name": obj.stem})


def create_build_script(linker_entries: List[LinkerEntry], ninja: ninja_syntax.Writer):
    built_objects: Set[Path] = set()
    archives: Set[Path] = set()

    ninja.rule(
        "libultra",
        description="build $target 2.0H",
        command=(
            f"make -B -j{min(os.cpu_count() or 1, 8)} -C ultralib VERSION=H MODERN_LD=1"
            " BUILD_ROOT=../build/ultralib BASE_DIR=../build/ultralib/extracted"
            f' CROSS={CROSS} COMPILER_DIR="{IDO_CC.resolve().parent}" TARGET=$target BUILD_AR=../$out'
        ),
    )

    ninja.rule(
        "bin",
        description="bin $in",
        command=f"{CROSS_LD} -r -b binary $in -o $out",
    )

    ninja.rule(
        "as",
        description="as $in",
        command=f"{CPP} {CPP_FLAGS} {COMMON_INCLUDES} -D_LANGUAGE_ASSEMBLY {GAME_VERSION_DEFINE} $in -o - | iconv -t EUC-JP | {CROSS_AS} -G0 {COMMON_INCLUDES} -EB -mtune=vr4300 -march=vr4300 -o $out && {O32_TOOL} $out",
    )

    ninja.rule(
        "rsp",
        description="rsp $in",
        command=f"{RSP_AS_PATH.as_posix()} -march=rsp -EB -G0 -I include --no-pad-sections --MD $out.d -o $out $in",
        depfile="$out.d",
    )

    ninja.rule(
        "rsp_ld",
        description="link $out",
        command=f"{CROSS_LD} -n -s -T $in -o $out && {CROSS_ELFEDIT} --output-type rel $out",
    )

    ninja.rule(
        "rsp_obj",
        description="link $out",
        command=f"{CROSS_LD} -r -T $in -o $out && {CROSS_OBJCOPY} --prefix-symbols=$name $out",
    )

    ninja.rule(
        "cc",
        description="cc $in",
        command=(
            f"{CPP} {CPP_FLAGS} {COMMON_INCLUDES} {IDO_DEFS} -MM -MF $out.d -MT $out $in"
            f" && {PYTHON} tools/asm_processor/build.py --input-enc=utf-8 --output-enc=EUC-JP"
            f" --asm-prelude {ASM_PROCESSOR_PRELUDE} {IDO_CC} -- {CROSS_AS} {AS_FLAGS} --"
            f" -G 0 -non_shared -fullwarn {GAME_WARNING_SUPPRESSIONS} -verbose -Xcpluscomm -nostdinc"
            f" -Wab,-r4300_mul $flags {MIPS_FLAGS} {COMMON_INCLUDES} {IDO_DEFS} -c -o $out $in"
        ),
        depfile="$out.d"
    )

    ninja.rule(
        "ld",
        description="link $out",
        command=f"{CROSS_LD} -Map {MAP_PATH} -T $in -o $out",
    )

    ninja.rule(
        "sha1sum",
        description=f"{PYTHON} {TOOLS_DIR}/checksum.py $in",
        command=f"{PYTHON} {TOOLS_DIR}/checksum.py $in && touch $out",
    )

    ninja.rule(
        "z64",
        description="rom $out",
        command=f"{CROSS_OBJCOPY} $in $out -O binary",
    )

    for entry in linker_entries:
        if entry.object_path is None or entry.object_path in built_objects:
            continue

        source = entry.src_paths[0]
        if entry.segment.type == "lib":
            archives.add(source.with_suffix(".a"))
            continue

        built_objects.add(entry.object_path)
        obj = str(entry.object_path)
        if source.suffix == ".c":
            if source == Path("src/ultralib/audio/csplayer.c"):
                variables = {"flags": "-O1 -g1", "defs": "-DNDEBUG"}
            else:
                variables = {"flags": OPT_FLAGS, "defs": "-D_DEBUG"}
            ninja.build(obj, "cc", str(source), implicit=[ASM_PROCESSOR_PRELUDE, str(IDO_CC)], variables=variables)
        elif source.suffix == ".s":
            ninja.build(obj, "as", str(source), implicit=str(O32_TOOL))
        elif source.suffix == ".bin":
            ninja.build(obj, "bin", str(source))
        elif entry.segment.type == "o" and source.parent == Path("rsp"):
            build_rsp(ninja, entry.object_path)
        else:
            sys.exit(f"Unsupported source: {source}")

    sdk_sources = sorted(
        str(path)
        for directory in ("ultralib/src", "ultralib/include")
        for path in Path(directory).rglob("*")
        if path.suffix in (".c", ".s", ".h", ".inc")
    )
    for archive in sorted(archives):
        manifest = Path("ultralib/base/H") / f"{archive.stem}.txt"
        if not manifest.is_file():
            sys.exit(f"Missing {manifest}")
        ninja.build(
            str(archive), "libultra",
            implicit=[
                "ultralib/Makefile", "ultralib/makefiles/ido.mk",
                "ultralib/tools/compile_sjis.py", "ultralib/tools/shiftjis_conv.py",
                str(O32_TOOL), str(IDO_CC), str(manifest), *sdk_sources,
            ],
            variables={"target": archive.stem},
        )

    ninja.build(
        ELF_PATH,
        "ld",
        [LD_PATH, *map(str, sorted(archives))],
        implicit=[str(obj) for obj in sorted(built_objects)],
    )

    ninja.build(
        Z64_PATH,
        "z64",
        ELF_PATH,
    )

    ninja.build(
        OK_PATH,
        "sha1sum",
        [Z64_PATH, f"checksum.{GAME_VERSION}.sha1"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Configure the project")
    parser.add_argument(
        "-c",
        "--clean",
        help="Clean extraction and build artifacts",
        action="store_true",
    )
    parser.add_argument(
        "-f",
        "--fullclean",
        help="Fully clean extraction and build artifacts",
        action="store_true",
    )
    parser.add_argument(
        "-i",
        "--setup",
        help="Download and extract IDO compiler",
        action="store_true",
    )
    parser.add_argument(
        "-b",
        "--build",
        help="Build",
        action="store_true",
    )
    parser.add_argument(
        "-s",
        "--split",
        help="Split",
        action="store_true",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        help="Verbose",
        action="store_true",
    )
    parser.add_argument(
        "--skip-trouble-assets",
        "--skip-trle-headers",
        dest="skip_trouble_assets",
        help="Skip generation of Trouble asset asm wrappers and headers",
        action="store_true",
    )
    args = parser.parse_args()

    if args.fullclean:
        fullclean(args.verbose)
    elif args.clean:
        clean(args.verbose)

    if args.setup:
        setup()

    if not any([args.split, args.build]):
        sys.exit(0)

    if not Path(f"baserom.{GAME_VERSION}.z64").exists():
        print(f"baserom.{GAME_VERSION}.z64 is missing!")
        sys.exit(1)

    if args.split:
        split.main(
            [Path(YAML_FILE)],
            modes=["all"],
            verbose=False,
            use_cache=not (args.clean or args.fullclean),
        )
        if not args.skip_trouble_assets:
            generate_trouble_asset_headers()

        linker_entries = split.linker_writer.entries
        with (ROOT / "build.ninja").open("w") as f:
            create_build_script(linker_entries, ninja_syntax.Writer(f, width=96))
        write_permuter_settings()

    if args.build:
        build_command = ["ninja"]
        if args.verbose:
            build_command += ["-v"]
            print(f"{CROSS_AS=}")
            print(f"{CROSS_LD=}")
            print(f"{CROSS_OBJCOPY=}")
            print(f"{CPP=}")
            print(f"{IDO_CC=}")
        subprocess.run(build_command, check=True)
