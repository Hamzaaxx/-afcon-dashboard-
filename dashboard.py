# dashboard.py
import streamlit as st
import pandas as pd
import plotly.express as px
import os
from pathlib import Path
import re
import numpy as np
from datetime import datetime

st.set_page_config(page_title="Africa Teams - Transfermarkt Dashboard", page_icon="🌍", layout="wide")

# -------------------------
# Helpers (market value etc)
# -------------------------
def clean_market_value(value):
    if pd.isna(value):
        return 0.0
    s = str(value).strip()
    if s == "" or s.lower() in {"n/a", "-", "na", "—"}:
        return 0.0
    s_clean = re.sub(r"[€$£\s\xa0]", "", s, flags=re.UNICODE)
    s_clean = s_clean.replace("–", "-").replace("Mio", "mio").replace("M", "m")
    s_clean_lower = s_clean.lower()
    multiplier = 1.0
    if "mio" in s_clean_lower:
        multiplier = 1_000_000.0
        s_clean_lower = s_clean_lower.replace("mio", "")
    elif s_clean_lower.endswith("m") and any(ch.isdigit() for ch in s_clean_lower):
        multiplier = 1_000_000.0
        s_clean_lower = s_clean_lower[:-1]
    elif s_clean_lower.endswith("k") and any(ch.isdigit() for ch in s_clean_lower):
        multiplier = 1_000.0
        s_clean_lower = s_clean_lower[:-1]
    elif "k" in s_clean_lower and any(ch.isdigit() for ch in s_clean_lower):
        s_clean_lower = s_clean_lower.replace("k", "")
        multiplier = 1_000.0
    s_num = re.sub(r"[^\d\.,\-]", "", s_clean_lower)
    if s_num.count(",") == 1 and s_num.count(".") == 0:
        s_num = s_num.replace(",", ".")
    if "." in s_num and "," in s_num:
        s_num = s_num.replace(",", "")
    if s_num.count(".") > 1:
        s_num = s_num.replace(".", "")
    try:
        if s_num == "" or s_num == "-" or s_num == ",":
            return 0.0
        val = float(s_num)
        return val * multiplier
    except Exception:
        m = re.search(r"-?\d+[\.,]?\d*", s_num)
        if m:
            try:
                return float(m.group(0).replace(",", ".")) * multiplier
            except:
                return 0.0
        return 0.0

def infer_age_from_dob(dob):
    """Try to extract birth year from various dob formats and compute age relative to 2024."""
    if pd.isna(dob):
        return np.nan
    s = str(dob).strip()
    if s.lower() in {"n/a", "-", ""}:
        return np.nan
    # common year-only or YYYY-MM-DD or DD.MM.YYYY or DD/MM/YYYY
    # try to find 4-digit year first
    m = re.search(r"(19|20)\d{2}", s)
    if m:
        try:
            year = int(m.group(0))
            return 2024 - year
        except:
            return np.nan
    return np.nan

@st.cache_data
def load_data_auto():
    current_dir = os.getcwd()
    base = Path(__file__).parent
    candidate_names = [
        base / "afcon_2025_all_players.csv",
        base / "africa_teams_players.csv",
        base / "afcon_all_players.csv",
        base / "equipe_maroc.csv",
        Path(current_dir) / "afcon_2025_all_players.csv",
        Path(current_dir) / "afcon_all_players.csv",
        Path(current_dir) / "equipe_maroc.csv",
    ]
    for p in candidate_names:
        try:
            if p.exists():
                try:
                    df = pd.read_csv(p, encoding="utf-8")
                except Exception:
                    df = pd.read_csv(p, encoding="latin-1")
                return df, str(p)
        except Exception:
            continue
    return None, None

def standardize_columns(df):
    df = df.copy()
    # player name
    if "player_name" in df.columns:
        df["player_name"] = df["player_name"].astype(str)
    elif "name" in df.columns:
        df["player_name"] = df["name"].astype(str)
    elif "player" in df.columns:
        df["player_name"] = df["player"].astype(str)
    elif "player_id" in df.columns and "player_url" in df.columns:
        # maybe rows like in your sample: first column is name
        text_cols = [c for c in df.columns if df[c].dtype == "object"]
        df["player_name"] = df[text_cols[0]].astype(str) if text_cols else ["Unknown"] * len(df)
    else:
        text_cols = [c for c in df.columns if df[c].dtype == "object"]
        df["player_name"] = df[text_cols[0]].astype(str) if text_cols else ["Unknown"] * len(df)

    # team / country columns
    if "team_country" not in df.columns and "team_name" in df.columns and df["team_name"].dtype == object:
        # some CSVs store country in team_name column; we try heuristics below later
        pass
    if "team_country" not in df.columns and "country" in df.columns:
        df["team_country"] = df["country"]
    if "team_name" not in df.columns and "team" in df.columns:
        df["team_name"] = df["team"]
    if "team_name" not in df.columns and "team_name" in df.columns:
        df["team_name"] = df["team_name"]

    # market value raw / numeric
    mv_candidates = [c for c in df.columns if "market" in c.lower() and "value" in c.lower()]
    if mv_candidates:
        df["market_value_raw"] = df[mv_candidates[0]]
    elif "market_value" in df.columns:
        df["market_value_raw"] = df["market_value"]
    elif "market_value_raw" in df.columns:
        df["market_value_raw"] = df["market_value_raw"]
    elif "market_value_eur" in df.columns:
        # already numeric (float)
        df["market_value_numeric"] = pd.to_numeric(df["market_value_eur"], errors="coerce").fillna(0.0)
        df["market_value_raw"] = df.get("market_value", df["market_value_numeric"])
    else:
        df["market_value_raw"] = df.get("market_value", "")

    if "market_value_numeric" not in df.columns:
        df["market_value_numeric"] = df["market_value_raw"].apply(clean_market_value)

    # age: prefer age column, else infer from date_of_birth
    if "age_numeric" not in df.columns:
        if "age" in df.columns:
            df["age_numeric"] = pd.to_numeric(df["age"].replace({"N/A": np.nan, "-": np.nan}), errors="coerce")
        else:
            df["age_numeric"] = pd.Series([np.nan]*len(df), index=df.index)

    # if missing ages, try date_of_birth
    if df["age_numeric"].isna().any() and "date_of_birth" in df.columns:
        inferred = df.loc[df["age_numeric"].isna(), "date_of_birth"].apply(infer_age_from_dob)
        df.loc[inferred.dropna().index, "age_numeric"] = inferred.dropna()

    # fallback: if birth_year column exists
    if df["age_numeric"].isna().any() and "birth_year" in df.columns:
        by = pd.to_numeric(df["birth_year"], errors="coerce")
        df.loc[df["age_numeric"].isna() & by.notna(), "age_numeric"] = 2024 - by

    # goals/assists safe numeric
    for col in ["goals", "assists"]:
        if col in df.columns:
            df[f"{col}_numeric"] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
        else:
            df[f"{col}_numeric"] = 0

    # position, club, nationality
    if "position" not in df.columns:
        df["position"] = df.get("pos", df.get("player_position", pd.NA))
    if "club" not in df.columns:
        df["club"] = df.get("club", df.get("team_name", pd.NA))
    if "nationality" not in df.columns and "country" in df.columns:
        df["nationality"] = df["country"]

    df["team_country"] = df.get("team_country", df.get("team_name", pd.NA))
    df["team_name"] = df.get("team_name", pd.NA)
    df["player_profile_url"] = df.get("player_profile_url", "")

    return df

# -------------------------
# Load data (auto or upload)
# -------------------------
st.sidebar.header("🔁 Données")
df_raw, found_path = load_data_auto()
if df_raw is None:
    st.sidebar.warning("Aucun CSV automatique trouvé. Téléverse un fichier CSV (format attendu: player/team columns).")
    uploaded = st.sidebar.file_uploader("Ou téléverse ton CSV ici", type=["csv"])
    if uploaded is not None:
        try:
            df_raw = pd.read_csv(uploaded)
            found_path = "uploaded"
            st.sidebar.success("CSV téléversé.")
        except Exception as e:
            st.sidebar.error(f"Erreur lecture fichier téléversé: {e}")
            df_raw = pd.DataFrame()
else:
    st.sidebar.success(f"Chargé: {found_path}")

if df_raw is None:
    df_raw = pd.DataFrame()

df = standardize_columns(df_raw)

# Sidebar debug
st.sidebar.markdown("### Aperçu des colonnes")
st.sidebar.write(df.columns.tolist())
if df.shape[0] > 0:
    st.sidebar.dataframe(df.head(5))

# -------------------------
# Filters (single-country click)
# -------------------------
st.title("🌍 Transfermarkt — Africa teams dashboard")
st.markdown("Tableau de bord multi-pays — clique sur un pays pour afficher ses joueurs.")

countries = sorted([c for c in df["team_country"].dropna().unique() if str(c) != "nan"])
positions = sorted([p for p in df["position"].dropna().unique() if str(p) != "nan"])
clubs = sorted([c for c in df["club"].dropna().unique() if str(c) != "nan"])

st.sidebar.header("🔍 Filtres")
country_options = ["All countries"] + countries
selected_country = st.sidebar.selectbox("Choisir un pays (clique pour afficher)", options=country_options, index=0)

sel_positions = st.sidebar.multiselect("Postes", options=positions, default=positions)
sel_clubs = st.sidebar.multiselect("Clubs", options=clubs, default=[])

# --- IMPORTANT FIX: use max_age_val not max_age ---
min_age_val = int(np.nanmin(df["age_numeric"].dropna())) if df["age_numeric"].dropna().shape[0] > 0 else 16
max_age_val = int(np.nanmax(df["age_numeric"].dropna())) if df["age_numeric"].dropna().shape[0] > 0 else 40
age_min, age_max = st.sidebar.slider("Tranche d'âge", min_age_val, max_age_val, (min_age_val, max_age_val))

min_mv = int(df["market_value_numeric"].dropna().min()) if df["market_value_numeric"].dropna().shape[0] > 0 else 0
max_mv = int(df["market_value_numeric"].dropna().max()) if df["market_value_numeric"].dropna().shape[0] > 0 else 100_000_000
mv_min, mv_max = st.sidebar.slider("Valeur marchande (€)", min_mv, max_mv, (min_mv, max_mv))

search_name = st.sidebar.text_input("Chercher joueur (nom)")

# Build mask
mask = pd.Series(True, index=df.index)
if selected_country != "All countries":
    mask &= df["team_country"] == selected_country
if sel_positions:
    mask &= df["position"].isin(sel_positions)
if sel_clubs:
    mask &= df["club"].isin(sel_clubs)
mask &= df["age_numeric"].between(age_min, age_max) | df["age_numeric"].isna()
mask &= df["market_value_numeric"].between(mv_min, mv_max)
if search_name:
    mask &= df["player_name"].str.contains(search_name, case=False, na=False)

df_filtered = df[mask].copy()

# -------------------------
# Top KPIs (adapt to selection)
# -------------------------
st.markdown("---")
k1, k2, k3, k4 = st.columns(4)
with k1:
    st.metric("👥 Joueurs affichés", f"{len(df_filtered)}")
with k2:
    avg_age = df_filtered["age_numeric"].dropna().mean()
    st.metric("📅 Âge moyen", f"{avg_age:.1f} ans" if not np.isnan(avg_age) else "N/A")
with k3:
    total_value_m = df_filtered["market_value_numeric"].sum() / 1_000_000.0
    st.metric("💰 Valeur totale (filtrée)", f"{total_value_m:.2f} M €")
with k4:
    avg_value_m = (df_filtered["market_value_numeric"].mean() / 1_000_000.0) if df_filtered["market_value_numeric"].dropna().shape[0] > 0 else np.nan
    st.metric("📊 Valeur moyenne/joueur", f"{avg_value_m:.2f} M €" if not np.isnan(avg_value_m) else "N/A")

# Country aggregation
st.markdown("---")
st.subheader("🌐 Valeur totale par pays")
country_agg = df_filtered.groupby("team_country", dropna=True)["market_value_numeric"].sum().reset_index()
country_agg["market_value_m"] = country_agg["market_value_numeric"] / 1_000_000.0
country_agg = country_agg.sort_values("market_value_numeric", ascending=False)
if country_agg.shape[0] > 0:
    fig_country = px.bar(country_agg.head(20), x="market_value_m", y="team_country", orientation="h",
                         labels={"market_value_m": "Valeur totale (M €)", "team_country": "Pays"})
    st.plotly_chart(fig_country, use_container_width=True, height=420)
else:
    st.info("Aucune donnée après filtrage pour l'agrégation par pays.")

# Charts & scatter
c1, c2 = st.columns(2)
with c1:
    st.subheader("📈 Distribution des âges")
    if df_filtered["age_numeric"].dropna().shape[0] > 0:
        fig_age = px.histogram(df_filtered.dropna(subset=["age_numeric"]), x="age_numeric", nbins=16,
                               labels={"age_numeric": "Âge", "count": "Nombre de joueurs"})
        fig_age.update_layout(showlegend=False)
        st.plotly_chart(fig_age, use_container_width=True, height=420)
    else:
        st.info("Pas de données d'âge valides à afficher.")

with c2:
    st.subheader("💎 Top 15 - Valeur marchande")
    if df_filtered["market_value_numeric"].dropna().sum() > 0:
        top_players = df_filtered.nlargest(15, "market_value_numeric")[["player_name", "team_country", "team_name", "club", "market_value_numeric"]]
        top_players["market_value_m"] = top_players["market_value_numeric"] / 1_000_000.0
        fig_top = px.bar(top_players[::-1], x="market_value_m", y="player_name", orientation="h",
                         hover_data=["team_country", "team_name", "club"],
                         labels={"market_value_m": "Valeur (M €)", "player_name": "Joueur"})
        fig_top.update_layout(showlegend=False, height=420)
        st.plotly_chart(fig_top, use_container_width=True)
    else:
        st.info("Pas de valeurs marchandes valides à afficher.")

st.subheader("🔄 Âge vs Valeur marchande")
scatter_df = df_filtered[(df_filtered["market_value_numeric"] > 0)]
if scatter_df.shape[0] > 0 and scatter_df["age_numeric"].dropna().shape[0] > 0:
    fig_scatter = px.scatter(scatter_df.dropna(subset=["age_numeric"]), x="age_numeric", y="market_value_numeric",
                             size="market_value_numeric", hover_name="player_name",
                             hover_data=["team_country", "team_name", "club"],
                             labels={"age_numeric": "Âge", "market_value_numeric": "Valeur (€)"})
    fig_scatter.update_layout(height=500)
    st.plotly_chart(fig_scatter, use_container_width=True)
else:
    st.info("Données insuffisantes pour afficher le nuage âge vs valeur marchande.")

# Players table: only visible when a country is clicked (selected)
st.markdown("---")
st.subheader("📋 Joueurs")

if selected_country == "All countries":
    st.info("Sélectionne un pays dans la barre latérale pour afficher ses joueurs (ou laissez 'All countries' pour afficher tout).")
    if country_agg.shape[0] > 0:
        st.write(country_agg[["team_country", "market_value_m"]].rename(columns={"team_country": "Pays", "market_value_m": "Valeur (M €)"}).head(20))
else:
    players_country = df_filtered[df_filtered["team_country"] == selected_country].copy()
    st.markdown(f"### Joueurs — {selected_country} ({len(players_country)})")
    if players_country.shape[0] == 0:
        st.write("Aucun joueur trouvé pour ce pays avec les filtres actuels.")
    else:
        teams_in_country = players_country["team_name"].fillna("N/A").unique().tolist()
        teams_in_country = sorted(teams_in_country)
        for team in teams_in_country:
            subset = players_country[players_country["team_name"].fillna("N/A") == team]
            with st.expander(f"{team} — {len(subset)} joueurs"):
                display_cols = ["player_name", "position", "age_numeric", "market_value_numeric", "club", "nationality"]
                available_display_cols = [c for c in display_cols if c in subset.columns]
                df_show = subset[available_display_cols].rename(columns={
                    "player_name": "Joueur",
                    "position": "Poste",
                    "age_numeric": "Âge",
                    "market_value_numeric": "Valeur (€)",
                    "club": "Club",
                    "nationality": "Nationalité"
                })
                if "Valeur (€)" in df_show.columns:
                    df_show["Valeur (€)"] = df_show["Valeur (€)"].fillna(0).astype(float).map("{:,.0f}".format)
                st.dataframe(df_show.sort_values(by=["Valeur (€)"], ascending=False).reset_index(drop=True), use_container_width=True)
        csv = players_country.to_csv(index=False).encode("utf-8")
        st.download_button(f"📥 Télécharger joueurs de {selected_country} (CSV)", data=csv, file_name=f"players_{selected_country}.csv", mime="text/csv")

st.markdown("---")
st.markdown("<div style='text-align:center; color:#666;'>Données extraites de Transfermarkt | Dashboard créé avec Streamlit</div>", unsafe_allow_html=True)
