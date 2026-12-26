SECTIONS
{
    .text 0 : ALIGN(16) SUBALIGN(8)
    {
        TextStart = .;
        *(.text .ovl*)
        TextEnd = .;
    }

    .data 0 : ALIGN(16)
    {
        DataStart = .;
        *(.data)
        DataEnd = .;
    }
}
