"""Read-only discovery and shared sidebar ref controls."""

from collections.abc import Callable

import streamlit as st

from impactanalyser.api.service import InvalidComparison, RefsRequest, ReportService
from impactanalyser.history.models import RepositoryRefs

_CUSTOM = ""
_CUSTOM_LABEL = "Custom ref or commit SHA"


def discover_refs(
    service: ReportService, repo: str, *, key: str, refresh_label: str,
    reset: Callable[[], None],
) -> tuple[RepositoryRefs | None, bool]:
    """Keep one discovery result per workflow and refresh only on input changes or demand."""
    previous = st.session_state.get(key)
    refresh = st.button(refresh_label)
    changed = previous is None or previous[0] != repo
    if changed or refresh:
        if previous is not None and changed:
            reset()
        try:
            with st.spinner("Discovering repository refs…"):
                refs = service.refs(RefsRequest(repo_path=repo))
        except ValueError as exc:
            reset()
            error = str(exc) if isinstance(exc, InvalidComparison) else "Enter a repository path."
            st.session_state[key] = (repo, None, error)
        else:
            st.session_state[key] = (repo, refs, "")
    _, refs, error = st.session_state[key]
    if error:
        st.error(f"Branch discovery unavailable. {error}")
    if refs is not None and (
        refs.local_branches_truncated or refs.remote_branches_truncated or refs.tags_truncated
    ):
        st.caption("Ref list truncated. Use a custom ref to select an omitted entry.")
    if refs is not None and refs.non_utf8_refs_omitted:
        st.caption("Some ref names could not be displayed as UTF-8. Use HEAD or a commit SHA.")
    return refs, changed or refresh


def select_ref(
    refs: RepositoryRefs, label: str, *, key: str, custom_label: str,
    suggested_base: bool = False, disabled: bool = False,
    on_change: Callable[[], None],
) -> str | None:
    labels = {
        f"refs/heads/{name}": "Local: HEAD" if name == "HEAD" else name
        for name in refs.local_branches
    }
    labels["HEAD"] = "HEAD"
    labels.update({f"refs/remotes/{name}": f"Remote: {name}" for name in refs.remote_branches})
    labels.update({f"refs/tags/{name}": f"Tag: {name}" for name in refs.tags})
    labels[_CUSTOM] = _CUSTOM_LABEL
    default = "HEAD"
    if suggested_base and (refs.default_base != "HEAD" or refs.current_branch == "HEAD"):
        default = f"refs/heads/{refs.default_base}"
    options = list(labels)
    if st.session_state.get(key) not in labels:
        st.session_state.pop(key, None)
    selected = st.selectbox(
        label, options, index=options.index(default if default in labels else "HEAD"),
        format_func=labels.__getitem__, key=key, disabled=disabled, on_change=on_change,
    )
    if selected != _CUSTOM:
        return selected
    return st.text_input(
        custom_label, max_chars=512, placeholder="HEAD~1 or a commit SHA",
        key=f"{key}_custom", disabled=disabled, on_change=on_change,
    ).strip() or None


def reset_ref_keys(*keys: str) -> None:
    for key in keys:
        st.session_state.pop(key, None)
        st.session_state.pop(f"{key}_custom", None)
