"""Small, read-only tables that do not need a compiled dataframe package."""
from html import escape

import streamlit as st


def table(rows):
    rows = list(rows)
    if not rows:
        return
    columns = list(dict.fromkeys(key for row in rows for key in row))
    def cell(value):
        return escape("—" if value is None else str(value))
    headers = "".join(f'<th scope="col">{cell(key)}</th>' for key in columns)
    contents = "".join("<tr>" + "".join(f"<td>{cell(row.get(key))}</td>"
                       for key in columns) + "</tr>" for row in rows)
    st.html('<div style="overflow-x:auto"><table style="width:100%;text-align:left">'
            f'<thead><tr>{headers}</tr></thead><tbody>{contents}</tbody></table></div>')
