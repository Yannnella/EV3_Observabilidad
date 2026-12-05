"""Página de observabilidad integrada en la app multipágina de Streamlit."""
import streamlit as st

from dashboard import render_dashboard

st.set_page_config(
    page_title="Observabilidad · Agente Duoc UC (EP3)",
    page_icon="📊",
    layout="wide",
)
render_dashboard(configurar_pagina=False)
