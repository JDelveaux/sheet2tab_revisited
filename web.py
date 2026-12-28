"""Browser interface: streamlit run web.py"""
import io, tempfile, zipfile
from pathlib import Path
import streamlit as st
import sheet2tab as s2t

st.title('Sheet2Tab')
kind = st.selectbox('Type', ['Chromatic', 'Diatonic'])
key = st.selectbox('Key', s2t.KEYS)
octave = st.selectbox('Hole-1 octave', ['Auto', 2, 3, 4, 5])
shift = st.number_input('Transpose (semitones)', -36, 36, 0)
style = st.selectbox('Output shows', s2t.STYLES)
play = st.selectbox('Play style', list(s2t.STYLE_PRESETS))
with st.expander('Experiment with your own effort numbers'):
    weights = [st.number_input(name, 0.0, 20.0, float(v), 0.5, key=f'{play} {name}') for name, v in
               zip(('Breath change', 'Slide change', 'Each hole moved'), s2t.STYLE_PRESETS[play])]
save_as = st.selectbox('Save as', s2t.SAVE_AS)
files = st.file_uploader('Sheet music', type=['mxl', 'musicxml', 'xml'], accept_multiple_files=True)

if st.button('Convert', disabled=not files):
    data, used, done = io.BytesIO(), set(), 0
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(data, 'w') as bundle:
        for i, f in enumerate(files):
            source = Path(tmp, str(i), Path(f.name).name)
            source.parent.mkdir()
            source.write_bytes(f.getvalue())
            target = s2t.free_name(tmp, source, used)
            try:
                st.text(s2t.convert(source, target, kind, key, None if octave == 'Auto' else octave,
                                     int(shift), style, weights).replace(' (click one to use it)', ''))
                try:
                    saved = s2t.export(target, save_as)
                except Exception as e:
                    st.warning(f'{f.name}: {e}')
                    saved = [target]
                for path in saved:
                    bundle.write(path, path.name)
                done += 1
            except Exception as e:
                st.error(f'{f.name}: {e}')
    if done:
        st.download_button('Download tabs (.zip)', data.getvalue(), 'HarmonicaTabs.zip')
