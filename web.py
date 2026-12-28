"""Browser interface: streamlit run web.py"""
import io, tempfile, zipfile
from pathlib import Path
import streamlit as st
import sheet2tab as s2t

st.set_page_config(page_title='Sheet2Tab', page_icon='🎵')
st.title('Sheet2Tab')
st.caption('Turn sheet music or MIDI into harmonica tab.')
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
files = st.file_uploader('Sheet music', type=['mxl', 'musicxml', 'xml', 'mid', 'midi'], accept_multiple_files=True, max_upload_size=10)

st.caption('MIDI: the highest track is used as the melody, and back-to-back repeats are folded. '
           'Sheet music files give the most faithful result.')
if st.button('Convert', type='primary', disabled=not files):
    made, used = {}, set()
    with st.spinner('Converting...'), tempfile.TemporaryDirectory() as tmp:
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
                    st.warning(f'{f.name}: PDF failed ({e})')
                    saved = [target]
                made.update({path.name: path.read_bytes() for path in saved})
            except Exception as e:
                st.error(f'{f.name}: {e}')
    if len(made) == 1:  # a single file downloads as itself, no zip
        (name, data), = made.items()
        st.download_button(f'Download {name}', data, name)
    elif made:
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as bundle:
            for name, content in made.items():
                bundle.writestr(name, content)
        st.download_button('Download all (.zip)', data.getvalue(), 'HarmonicaTabs.zip')
