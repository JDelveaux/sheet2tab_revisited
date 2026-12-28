# Sheet2Tab

Turns MusicXML sheet music (`.mxl`, `.musicxml`) or MIDI (`.mid`) into chromatic or diatonic harmonica tab.

Notation: `4` blow, `(4)` draw, `*` slide in.

## Use it on your computer

1. Install Python 3 from python.org.
2. Download this project (green **Code** button, then **Download ZIP**) and unzip it.
3. In that folder, run `pip install -r requirements.txt`, then `python sheet2tab.py`.

## Your own rules

Click **Show rules file** in the program. Rules files are Python code, so only use ones from people you trust.

## MIDI files

The highest track is treated as the melody. Passages of 4, 8, 12... bars played twice in a row become repeats. D.C. and D.S. jumps are not recreated.
