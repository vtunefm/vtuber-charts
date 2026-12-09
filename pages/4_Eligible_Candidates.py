import streamlit as st

import ui

st.set_page_config(page_title="Eligible Candidates — VTune FM", page_icon="📻", layout="wide")
ui.inject()

st.page_link("app.py", label="← Back")
st.title("Eligible Candidates")
st.markdown("**Current eligible candidates on the VTune FM Billboard Charts.**")
st.caption(
    "Every channel below is already on the panel and can chart. "
    "If your name is missing, ask to be added — a name and a YouTube channel link "
    "are both required to qualify."
)

rows = ui.load_channels()

if rows:
    st.link_button("Add me to the charts", ui.MAILTO)
    st.caption("Opens a mail to vtunefm@gmail.com · subject “Add me to the charts!”")

st.divider()

if not rows:
    st.info("Channel list not built yet.")
else:
    query = st.text_input("Search the list", placeholder="Name or handle…")
    q = query.strip().lstrip("@")

    if q:
        key = q.casefold()
        hits = [
            r for r in rows
            if key in r["name"].casefold() or key in r["handle"].casefold().lstrip("@")
        ]
        st.caption(f"{len(hits)} of {len(rows)} channels match “{q}”")
    else:
        hits = rows
        st.caption(f"All {len(rows)} eligible channels, A–Z.")

    if hits:
        st.markdown(ui.candidate_list(hits, q), unsafe_allow_html=True)
    else:
        st.info(f"No channel matches “{q}”. If that's you, you're not on the panel yet.")
        st.link_button("Add me to the charts", ui.MAILTO)
