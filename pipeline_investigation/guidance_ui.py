"""Render live and saved guidance without requesting or storing code context."""

import streamlit as st


def show_guidance(guidance, checkpoint_names, *, saved=False):
    st.subheader("Saved investigation guidance" if saved else "Investigation guidance")
    st.caption("Possible explanations are hypotheses. Verify them before assigning a cause.")
    if not any(item["suggestions"] for item in guidance):
        st.caption("No evidence triggered guidance for the compared transitions.")
        return
    expand_saved = saved
    for item in guidance:
        if not item["suggestions"]:
            continue
        before, after = item["before_position"], item["after_position"]
        label = "Saved guidance" if saved else "Guidance"
        with st.expander(f"{label} for transition {before}", expanded=expand_saved):
            st.text(f"{checkpoint_names[before - 1]} → {checkpoint_names[after - 1]}")
            for suggestion in item["suggestions"]:
                st.markdown("**Observed evidence**")
                st.text(suggestion["evidence"])
                if suggestion["possible_explanation"]:
                    st.markdown("**Possible explanation**")
                    st.text(suggestion["possible_explanation"])
                st.markdown("**Recommended check**")
                st.text(suggestion["next_step"])
                if suggestion["limitation"]:
                    st.text(suggestion["limitation"])
        expand_saved = False
