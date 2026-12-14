"""Turn Segoe UI Variable's spacing accents back into ordinary characters.

The font classes U+0060 (backtick) and the other spacing accents (´ ¨ ¯ ¸ ˆ ˇ ˘ ˙ ˚ ˛ ˜ ˝ and Greek tonos and friends) as marks in GDEF,
and lists them as marks in its GPOS mark positioning.
HarfBuzz, which Chromium and Firefox shape with, then gives a backtick zero width and attaches it to the previous letter,
so the closing backtick of "`rerun`" draws as an accent over the "n".
Only characters whose Unicode category is not a combining mark change; real combining accents keep attaching.
"""

import sys
import unicodedata

from fontTools.ttLib import TTFont

BASE_CLASS = 1
MARK_CLASS = 3
MARK_TO_BASE = 4
MARK_TO_MARK = 6
EXTENSION = 9


def patch(source_file, target_file):
    font = TTFont(source_file)
    if "GDEF" not in font or font["GDEF"].table.GlyphClassDef is None:
        font.save(target_file)
        return
    classes = font["GDEF"].table.GlyphClassDef.classDefs
    spacing = {
        glyph
        for codepoint, glyph in font.getBestCmap().items()
        if classes.get(glyph) == MARK_CLASS
        and not unicodedata.category(chr(codepoint)).startswith("M")
    }
    for glyph in spacing:
        classes[glyph] = BASE_CLASS
    if "GPOS" in font:
        for lookup in font["GPOS"].table.LookupList.Lookup:
            for subtable in lookup.SubTable:
                if lookup.LookupType == EXTENSION:
                    subtable = subtable.ExtSubTable
                if subtable.LookupType == MARK_TO_BASE:
                    coverage, marks = subtable.MarkCoverage, subtable.MarkArray
                elif subtable.LookupType == MARK_TO_MARK:
                    coverage, marks = subtable.Mark1Coverage, subtable.Mark1Array
                else:
                    continue
                kept = [
                    index
                    for index, glyph in enumerate(coverage.glyphs)
                    if glyph not in spacing
                ]
                coverage.glyphs = [coverage.glyphs[index] for index in kept]
                marks.MarkRecord = [marks.MarkRecord[index] for index in kept]
                marks.MarkCount = len(kept)
    font.save(target_file)


if __name__ == "__main__":
    patch(sys.argv[1], sys.argv[2])
