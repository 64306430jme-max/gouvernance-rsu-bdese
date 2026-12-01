import duckdb
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from db_supabase import (
    COLONNES_HIST,
    COLONNES_INFRA,
    ajouter_plan_action,
    charger_donnees_socle,
    importer_historique_annuel,
    importer_suivi_mensuel,
    lire_fichier_upload,
    lister_organisations,
    lister_plans_action,
)

# ==============================================================================
# 1. CONFIGURATION DE LA PAGE & STYLE
# ==============================================================================
st.set_page_config(
    page_title="Pilotage RSU / BDESE & Gouvernance 360",
    page_icon="🏛️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .kpi-card {
        background-color: #ffffff;
        border: 1px solid #e5e7eb;
        border-radius: 10px;
        padding: 16px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        margin-bottom: 10px;
    }
    .kpi-title { font-size: 0.85rem; color: #6b7280; font-weight: 600; text-transform: uppercase; }
    .kpi-value { font-size: 1.65rem; color: #111827; font-weight: 700; margin: 4px 0; }
    .kpi-sub { font-size: 0.82rem; color: #374151; }
    .badge-vert { background:#dcfce7; color:#166534; padding:3px 8px; border-radius:99px; font-weight:600; font-size:0.78rem; }
    .badge-orange { background:#fef3c7; color:#92400e; padding:3px 8px; border-radius:99px; font-weight:600; font-size:0.78rem; }
    .badge-rouge { background:#fee2e2; color:#991b1b; padding:3px 8px; border-radius:99px; font-weight:600; font-size:0.78rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ==============================================================================
# 2. FONCTIONS MÉTIER : ÉTAT À DATE, FEUX TRICOLORES & PROJECTION N+5
# ==============================================================================
def evaluer_feu(code_ind: str, valeur: float, df_ref: pd.DataFrame) -> tuple[str, str, float]:
    if df_ref.empty or code_ind not in df_ref["code"].values:
        return '<span class="badge-orange">🟠 Référentiel non chargé</span>', "#d97706", 0.0
    row = df_ref[df_ref["code"] == code_ind].iloc[0]
    ecart = valeur - float(row["moyenne_strate"])

    if row["sens"] == "lower_better":
        if valeur <= float(row["seuil_vert"]):
            return '<span class="badge-vert">🟢 Conforme / Performant</span>', "#16a34a", ecart
        elif valeur <= float(row["seuil_orange"]):
            return '<span class="badge-orange">🟠 Vigilance strate</span>', "#d97706", ecart
        return '<span class="badge-rouge">🔴 Alerte gouvernance</span>', "#dc2626", ecart
    else:
        if valeur >= float(row["seuil_vert"]):
            return '<span class="badge-vert">🟢 Conforme / Performant</span>', "#16a34a", ecart
        elif valeur >= float(row["seuil_orange"]):
            return '<span class="badge-orange">🟠 Vigilance strate</span>', "#d97706", ecart
        return '<span class="badge-rouge">🔴 Alerte gouvernance</span>', "#dc2626", ecart


def consolider_etat_courant(con: duckdb.DuckDBPyConnection, annee_cible: int, df_hist: pd.DataFrame) -> dict:
    """Agrège les données mensuelles d'une année en cours ou bascule sur la dernière année historique."""
    has_infra = con.execute("SELECT COUNT(*) FROM infra_courante").fetchone()[0] > 0

    # Valeurs par défaut issues de la dernière année historique connue si dispo
    base = {
        "etp": 220.0,
        "oeuvres_soc_eur": 605.0,
        "formation_pct": 0.90,
        "delai_recrut_j": 107.0,
        "turnover_pct": 9.3,
        "score_rse": 59.0,
        "score_marque_emp": 52.0,
    }
    if not df_hist.empty:
        last_h = df_hist.sort_values("annee").iloc[-1]
        for k in ["etp", "oeuvres_soc_eur", "formation_pct", "delai_recrut_j", "turnover_pct", "score_rse", "score_marque_emp"]:
            if k in last_h and pd.notna(last_h[k]):
                base[k] = float(last_h[k])

    if not has_infra:
        ms_fallback = float(df_hist.sort_values("annee").iloc[-1]["chapitre_012_ke"]) if not df_hist.empty else 9500.0
        abs_fallback = float(df_hist.sort_values("annee").iloc[-1]["absenteisme_pct"]) if not df_hist.empty else 9.5
        return {
            "annee": annee_cible,
            "statut": "Consolidé annuel",
            "etp": round(base["etp"], 1),
            "budget_vote_ke": round(ms_fallback, 1),
            "realise_11m_ke": round(ms_fallback, 1),
            "chapitre_012_ke": round(ms_fallback, 1),
            "derapage_012_pct": 0.0,
            "absenteisme_pct": round(abs_fallback, 2),
            **base,
        }

    mois_max = con.execute("SELECT MAX(mois) FROM infra_courante").fetchone()[0] or 12
    mois_real = min(int(mois_max), 11)

    res = con.execute(
        f"""
        SELECT
            SUM(CASE WHEN mois = {mois_real} THEN etp ELSE 0 END) AS etp_actuel,
            SUM(budget_vote_ke) AS budget_vote_annuel_ke,
            SUM(depense_012_ke) AS atterrissage_012_ke,
            SUM(CASE WHEN mois <= {mois_real} THEN depense_012_ke ELSE 0 END) AS realise_ke,
            SUM(absenteisme_pct * NULLIF(etp, 0)) / NULLIF(SUM(CASE WHEN etp > 0 THEN etp ELSE 0 END), 0) AS abs_pondere
        FROM infra_courante
        """
    ).fetchone()

    etp_val, budget_vote, atterrissage_012, realise_ke, abs_val = res
    etp_final = float(etp_val) if etp_val and float(etp_val) > 0 else base["etp"]
    budget_final = float(budget_vote) if budget_vote and float(budget_vote) > 0 else 1.0
    att_final = float(atterrissage_012) if atterrissage_012 else 0.0
    real_final = float(realise_ke) if realise_ke else 0.0
    abs_final = float(abs_val) if abs_val else 9.0
    derapage_pct = ((att_final - budget_final) / budget_final) * 100.0

    return {
        "annee": annee_cible,
        "statut": "État à date + Atterrissage",
        "etp": round(etp_final, 1),
        "budget_vote_ke": round(budget_final, 1),
        "realise_11m_ke": round(real_final, 1),
        "chapitre_012_ke": round(att_final, 1),
        "derapage_012_pct": round(derapage_pct, 2),
        "absenteisme_pct": round(abs_final, 2),
        "oeuvres_soc_eur": base["oeuvres_soc_eur"],
        "formation_pct": base["formation_pct"],
        "delai_recrut_j": base["delai_recrut_j"],
        "turnover_pct": base["turnover_pct"],
        "score_rse": base["score_rse"],
        "score_marque_emp": base["score_marque_emp"],
    }


def projeter_5_ans(
    etat_courant: dict,
    gvt_annuel_pct: float,
    rifseep_annuel_pct: float,
    taux_remplacement_pct: float,
    cible_oeuvres_soc_eur: float,
    cible_formation_pct: float,
    budget_rse_qvct_ke: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    an0 = int(etat_courant["annee"])
    annees = [an0 + i for i in range(1, 6)]
    taux_depart_retraite = 0.042

    rows_fil_eau, rows_arbitre = [], []

    fe_etp = etat_courant["etp"]
    fe_ms = etat_courant["chapitre_012_ke"]
    fe_abs = etat_courant["absenteisme_pct"]
    fe_marque = etat_courant["score_marque_emp"]
    fe_rse = etat_courant["score_rse"]

    ar_etp = etat_courant["etp"]
    ar_ms_base = etat_courant["chapitre_012_ke"]
    ar_abs = etat_courant["absenteisme_pct"]

    for idx, an in enumerate(annees, start=1):
        progress = idx / 5.0

        fe_abs = min(13.5, fe_abs + 0.22)
        fe_ms = fe_ms * (1 + gvt_annuel_pct / 100.0) + (fe_ms * 0.0025)
        fe_marque = max(40.0, fe_marque - 1.2)
        fe_rse = min(75.0, fe_rse + 1.0)

        rows_fil_eau.append(
            {
                "annee": an,
                "statut": "Fil de l'eau",
                "etp": round(fe_etp, 1),
                "chapitre_012_ke": round(fe_ms, 1),
                "absenteisme_pct": round(fe_abs, 2),
                "oeuvres_soc_eur": etat_courant["oeuvres_soc_eur"],
                "formation_pct": etat_courant["formation_pct"],
                "delai_recrut_j": round(etat_courant["delai_recrut_j"] + idx * 2.5, 1),
                "turnover_pct": round(etat_courant["turnover_pct"] + idx * 0.2, 2),
                "score_rse": round(fe_rse, 1),
                "score_marque_emp": round(fe_marque, 1),
                "economie_couts_caches_ke": 0.0,
            }
        )

        departs = ar_etp * taux_depart_retraite
        recrutements = departs * (taux_remplacement_pct / 100.0)
        ratio_etp = (ar_etp - departs + recrutements) / max(ar_etp, 1.0)
        ar_etp = ar_etp * ratio_etp

        oeuvres_an = etat_courant["oeuvres_soc_eur"] + (cible_oeuvres_soc_eur - etat_courant["oeuvres_soc_eur"]) * progress
        form_an = etat_courant["formation_pct"] + (cible_formation_pct - etat_courant["formation_pct"]) * progress

        delta_oeuvres_ke = ((oeuvres_an - etat_courant["oeuvres_soc_eur"]) * ar_etp) / 1000.0
        delta_form_ke = ar_ms_base * ((form_an - etat_courant["formation_pct"]) / 100.0)

        levier_form = (form_an - 1.0) * 0.35
        levier_social = (oeuvres_an - 600.0) / 500.0
        levier_qvct = (budget_rse_qvct_ke - 25.0) / 60.0
        surcharge_non_rempl = max(0.0, (95.0 - taux_remplacement_pct) * 0.045)

        inflexion_abs = -(0.28 * levier_form + 0.25 * levier_social + 0.32 * levier_qvct) + surcharge_non_rempl + 0.08
        ar_abs = float(np.clip(ar_abs + inflexion_abs, 6.0, 15.0))

        pts_abs_evites = fe_abs - ar_abs
        economie_abs_ke = ar_ms_base * (pts_abs_evites * 0.0135)

        taux_evol_unitaire = (gvt_annuel_pct + rifseep_annuel_pct) / 100.0
        ar_ms_base = ar_ms_base * ratio_etp * (1.0 + taux_evol_unitaire)
        ms_nette_totale = ar_ms_base + delta_oeuvres_ke + delta_form_ke + budget_rse_qvct_ke - economie_abs_ke

        score_rse_an = float(np.clip(etat_courant["score_rse"] + idx * (1.1 + budget_rse_qvct_ke / 28.0), 30.0, 96.0))
        score_marque_an = float(
            np.clip(
                etat_courant["score_marque_emp"]
                + idx
                * (rifseep_annuel_pct * 1.6 + levier_social * 2.8 + levier_form * 2.0 - surcharge_non_rempl * 2.5),
                25.0,
                95.0,
            )
        )
        ar_delai = float(np.clip(107.0 - (score_marque_an - 52.0) * 1.15, 40.0, 145.0))
        ar_turnover = float(np.clip(9.3 - (score_marque_an - 52.0) * 0.09, 4.0, 14.5))

        rows_arbitre.append(
            {
                "annee": an,
                "statut": "Scénario Arbitré",
                "etp": round(ar_etp, 1),
                "chapitre_012_ke": round(ms_nette_totale, 1),
                "absenteisme_pct": round(ar_abs, 2),
                "oeuvres_soc_eur": round(oeuvres_an, 0),
                "formation_pct": round(form_an, 2),
                "delai_recrut_j": round(ar_delai, 0),
                "turnover_pct": round(ar_turnover, 2),
                "score_rse": round(score_rse_an, 1),
                "score_marque_emp": round(score_marque_an, 1),
                "economie_couts_caches_ke": round(economie_abs_ke, 1),
            }
        )

    return pd.DataFrame(rows_fil_eau), pd.DataFrame(rows_arbitre)


def csv_modele_historique() -> bytes:
    df_sample = pd.DataFrame(
        [
            {
                "annee": 2022,
                "statut": "Historique RSU",
                "etp": 145.0,
                "chapitre_012_ke": 5820.0,
                "absenteisme_pct": 8.6,
                "oeuvres_soc_eur": 610.0,
                "formation_pct": 1.20,
                "delai_recrut_j": 78.0,
                "turnover_pct": 6.8,
                "score_rse": 52.0,
                "score_marque_emp": 64.0,
            },
            {
                "annee": 2023,
                "statut": "Historique RSU",
                "etp": 148.0,
                "chapitre_012_ke": 6050.0,
                "absenteisme_pct": 9.1,
                "oeuvres_soc_eur": 640.0,
                "formation_pct": 1.15,
                "delai_recrut_j": 84.0,
                "turnover_pct": 7.4,
                "score_rse": 56.0,
                "score_marque_emp": 61.0,
            },
        ]
    )
    return df_sample.to_csv(index=False, sep=";").encode("utf-8-sig")


def csv_modele_mensuel() -> bytes:
    df_sample = pd.DataFrame(
        [
            {
                "annee": 2026,
                "mois": 1,
                "statut_mois": "Réalisé DSN",
                "filiere": "Technique & Voirie",
                "etp": 52.0,
                "budget_vote_ke": 180.0,
                "depense_012_ke": 182.5,
                "absenteisme_pct": 10.4,
                "postes_vacants_90j": 3,
                "fins_cdd_30j": 1,
                "heures_sup": 140,
            },
            {
                "annee": 2026,
                "mois": 2,
                "statut_mois": "Réalisé DSN",
                "filiere": "Administrative",
                "etp": 35.0,
                "budget_vote_ke": 135.0,
                "depense_012_ke": 134.2,
                "absenteisme_pct": 6.5,
                "postes_vacants_90j": 1,
                "fins_cdd_30j": 0,
                "heures_sup": 42,
            },
        ]
    )
    return df_sample.to_csv(index=False, sep=";").encode("utf-8-sig")


# ==============================================================================
# 3. SÉLECTION D'ORGANISATION & CHARGEMENT SUPABASE + DUCKDB
# ==============================================================================
if "org_active" not in st.session_state:
    st.session_state["org_active"] = "demo_val_d_ille"

liste_orgs = lister_organisations()
if st.session_state["org_active"] not in liste_orgs:
    liste_orgs.append(st.session_state["org_active"])

with st.sidebar:
    st.markdown("### 🏛️ Périmètre & Navigation")
    org_choisie = st.selectbox(
        "Collectivité / Structure active",
        options=liste_orgs,
        index=liste_orgs.index(st.session_state["org_active"]),
    )
    st.session_state["org_active"] = org_choisie
    st.divider()

    mode_vue = st.radio(
        "Vue active",
        options=[
            "🧭 Gouvernance Stratégique",
            "⚙️ Pilotage Opérationnel",
            "📥 Importer mes fichiers",
        ],
        index=0,
    )

df_ref, df_hist_raw, df_infra_all = charger_donnees_socle(st.session_state["org_active"])
df_hist = df_hist_raw.drop(columns=["id", "organisation_id"], errors="ignore") if not df_hist_raw.empty else pd.DataFrame()

annees_infra = sorted([int(a) for a in df_infra_all["annee"].dropna().unique()]) if (not df_infra_all.empty and "annee" in df_infra_all.columns) else []
annee_courante = annees_infra[-1] if annees_infra else 2026
df_infra_courante = (
    df_infra_all[df_infra_all["annee"] == annee_courante].copy()
    if (not df_infra_all.empty and "annee" in df_infra_all.columns)
    else pd.DataFrame(columns=COLONNES_INFRA)
)

con = duckdb.connect(database=":memory:")
con.register("infra_courante", df_infra_courante)


# ==============================================================================
# 4. VUE 3 : IMPORT DE FICHIERS (HISTORIQUE ANNUEL + SUIVI MENSUEL)
# ==============================================================================
if "Importer" in mode_vue:
    st.title("📥 Import de Données (Historique RSU/BDESE & Suivi Mensuel)")
    st.markdown(
        "Alimentez ou créez une collectivité / structure dans **Supabase** à partir de fichiers **CSV** ou **Excel (`.xlsx`)**."
    )

    col_org1, col_org2 = st.columns([1.5, 1.5])
    with col_org1:
        nouvelle_org = st.text_input(
            "Identifiant de la structure cible (sans espace, ex. : `commune_rennes_est`)",
            value=st.session_state["org_active"],
        ).strip().lower().replace(" ", "_")

    with col_org2:
        st.markdown("<br>", unsafe_allow_html=True)
        st.caption(f"Structure sélectionnée pour l'import : **`{nouvelle_org or 'non défini'}`**")

    st.divider()

    tab_hist, tab_mens = st.tabs([
        "📊 1. Historique Annuel (RSU / BDESE — plusieurs années)",
        "🗓️ 2. Suivi Mensuel (Paie / DSN / Filières)",
    ])

    # --- Onglet 1 : Historique annuel ---
    with tab_hist:
        st.markdown("Téléchargez le modèle CSV si besoin, complétez vos années (ex. 2021–2025), puis importez votre fichier `.csv` ou `.xlsx`.")
        st.download_button(
            "⬇️ Télécharger le modèle CSV — Historique Annuel",
            data=csv_modele_historique(),
            file_name="modele_historique_rsu_bdese.csv",
            mime="text/csv",
        )
        st.caption("Colonnes attendues : `" + "`, `".join(COLONNES_HIST) + "`")

        up_hist = st.file_uploader("Choisir un fichier Historique Annuel (.csv ou .xlsx)", type=["csv", "xlsx", "xls"], key="up_hist")
        if up_hist is not None and nouvelle_org:
            try:
                df_prev_h = lire_fichier_upload(up_hist)
                st.dataframe(df_prev_h.head(10), use_container_width=True, hide_index=True)
                if st.button("✅ Enregistrer l'Historique Annuel dans Supabase", type="primary", key="btn_save_hist"):
                    nb = importer_historique_annuel(df_prev_h, nouvelle_org)
                    st.session_state["org_active"] = nouvelle_org
                    st.cache_data.clear()
                    st.success(f"{nb} ligne(s) d'historique enregistrée(s) pour `{nouvelle_org}` !")
                    st.rerun()
            except Exception as e:
                st.error(f"Erreur de lecture du fichier : {e}")

    # --- Onglet 2 : Suivi mensuel ---
    with tab_mens:
        st.markdown("Importez vos données mensuelles par filière ou service (budget voté, dépenses chapitre 012, absentéisme, postes vacants, fins de CDD, heures sup).")
        st.download_button(
            "⬇️ Télécharger le modèle CSV — Suivi Mensuel",
            data=csv_modele_mensuel(),
            file_name="modele_suivi_mensuel_dsn.csv",
            mime="text/csv",
        )
        st.caption("Colonnes attendues : `" + "`, `".join(COLONNES_INFRA) + "`")

        up_mens = st.file_uploader("Choisir un fichier Suivi Mensuel (.csv ou .xlsx)", type=["csv", "xlsx", "xls"], key="up_mens")
        if up_mens is not None and nouvelle_org:
            try:
                df_prev_m = lire_fichier_upload(up_mens)
                st.dataframe(df_prev_m.head(10), use_container_width=True, hide_index=True)
                if st.button("✅ Enregistrer le Suivi Mensuel dans Supabase", type="primary", key="btn_save_mens"):
                    nb = importer_suivi_mensuel(df_prev_m, nouvelle_org)
                    st.session_state["org_active"] = nouvelle_org
                    st.cache_data.clear()
                    st.success(f"{nb} ligne(s) mensuelle(s) enregistrée(s) pour `{nouvelle_org}` !")
                    st.rerun()
            except Exception as e:
                st.error(f"Erreur de lecture du fichier : {e}")


# ==============================================================================
# 5. VUES 1 & 2 : GOUVERNANCE STRATÉGIQUE & PILOTAGE OPÉRATIONNEL
# ==============================================================================
else:
    with st.sidebar:
        st.divider()
        st.markdown(f"### 🎛️ Simulateur (+5 ans dès {annee_courante + 1})")
        preset = st.selectbox(
            "Pré-configuration rapide",
            [
                "Personnalisé / Arbitrage libre",
                "Investissement Social & Attractivité",
                "Rigueur Budgétaire Stricte",
            ],
        )

        if preset == "Investissement Social & Attractivité":
            def_rifseep, def_rempl, def_oeuvres, def_form, def_rse = 1.2, 100, 920, 1.55, 85
        elif preset == "Rigueur Budgétaire Stricte":
            def_rifseep, def_rempl, def_oeuvres, def_form, def_rse = 0.0, 86, 550, 0.70, 15
        else:
            def_rifseep, def_rempl, def_oeuvres, def_form, def_rse = 0.6, 98, 780, 1.30, 55

        gvt_pct = st.slider("GVT & mesures nationales (socle %/an)", 0.5, 3.0, 1.35, 0.05)
        rifseep_pct = st.slider("Politique salariale / RIFSEEP (%/an)", -0.5, 2.5, def_rifseep, 0.1)
        rempl_pct = st.slider("Remplacement des départs retraite (%)", 75, 110, def_rempl, 1)
        oeuvres_cible = st.slider("Action sociale & PSC cible (+5 ans, €/agent)", 450, 1200, def_oeuvres, 10)
        form_cible = st.slider("Plan de formation cible (% Masse Sal.)", 0.50, 2.20, def_form, 0.05)
        budget_rse_ke = st.slider("Budget annuel Prévention QVCT & RSE (k€/an)", 0, 150, def_rse, 5)

    etat_courant = consolider_etat_courant(con, annee_courante, df_hist)
    df_fil_eau, df_arbitre = projeter_5_ans(
        etat_courant, gvt_pct, rifseep_pct, rempl_pct, oeuvres_cible, form_cible, budget_rse_ke
    )

    cols_communes = [
        "annee",
        "statut",
        "etp",
        "chapitre_012_ke",
        "absenteisme_pct",
        "oeuvres_soc_eur",
        "formation_pct",
        "delai_recrut_j",
        "turnover_pct",
        "score_rse",
        "score_marque_emp",
    ]
    etat_row = pd.DataFrame([{k: etat_courant.get(k, 0) for k in cols_communes}])

    if not df_hist.empty:
        df_h_clean = df_hist[[c for c in cols_communes if c in df_hist.columns]].sort_values("annee")
        df_h_sans_courante = df_h_clean[df_h_clean["annee"] != annee_courante]
        df_passe_present = pd.concat([df_h_sans_courante, etat_row], ignore_index=True).sort_values("annee")
    else:
        df_passe_present = etat_row

    if "Gouvernance" in mode_vue:
        an_fin = annee_courante + 5
        st.title(f"🧭 Cockpit de Gouvernance Stratégique ({int(df_passe_present['annee'].min())} – {an_fin})")
        st.caption(f"Structure : `{st.session_state['org_active']}` • Exercice de référence : **{annee_courante}**")

        st.subheader(f"1. État de santé à date ({annee_courante} vs Moyennes de Strate)")
        c1, c2, c3, c4 = st.columns(4)

        with c1:
            badge, _, _ = evaluer_feu("derapage_012", etat_courant["derapage_012_pct"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Atterrissage Chapitre 012 ({annee_courante})</div>
                    <div class="kpi-value">{etat_courant['chapitre_012_ke']:,.0f} k€</div>
                    <div class="kpi-sub">Écart vs Budget voté : <b>{etat_courant['derapage_012_pct']:+.2f}%</b> ({etat_courant['etp']} ETP)<br>{badge}</div>
                </div>""".replace(",", " "),
                unsafe_allow_html=True,
            )

        with c2:
            badge, _, ecart = evaluer_feu("absenteisme", etat_courant["absenteisme_pct"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Taux d'absentéisme {annee_courante}</div>
                    <div class="kpi-value">{etat_courant['absenteisme_pct']} %</div>
                    <div class="kpi-sub">Moyenne strate : <b>9.2 %</b> ({ecart:+.1f} pt)<br>{badge}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with c3:
            badge, _, _ = evaluer_feu("marque_emp", etat_courant["score_marque_emp"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Indice Marque Employeur</div>
                    <div class="kpi-value">{etat_courant['score_marque_emp']:.0f} / 100</div>
                    <div class="kpi-sub">Délai recrutement : <b>{etat_courant['delai_recrut_j']:.0f} j</b><br>{badge}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with c4:
            badge, _, ecart = evaluer_feu("score_rse", etat_courant["score_rse"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Score RSE & Transition</div>
                    <div class="kpi-value">{etat_courant['score_rse']:.0f} / 100</div>
                    <div class="kpi-sub">Moyenne strate : <b>56 / 100</b> ({ecart:+.0f} pts)<br>{badge}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        st.subheader("2. Trajectoires comparées (Rétrospective, État courant & Projections +5 ans)")
        col_g1, col_g2 = st.columns(2)
        df_plot_fe = pd.concat([df_passe_present.tail(1), df_fil_eau], ignore_index=True)
        df_plot_ar = pd.concat([df_passe_present.tail(1), df_arbitre], ignore_index=True)

        with col_g1:
            fig_ms = go.Figure()
            fig_ms.add_trace(go.Scatter(x=df_passe_present["annee"], y=df_passe_present["chapitre_012_ke"], mode="lines+markers", name=f"Réalisé & {annee_courante}", line=dict(color="#1e293b", width=3)))
            fig_ms.add_trace(go.Scatter(x=df_plot_fe["annee"], y=df_plot_fe["chapitre_012_ke"], mode="lines+markers", name="Fil de l'eau", line=dict(color="#94a3b8", width=2.5, dash="dash")))
            fig_ms.add_trace(go.Scatter(x=df_plot_ar["annee"], y=df_plot_ar["chapitre_012_ke"], mode="lines+markers", name="Scénario Arbitré", line=dict(color="#2563eb", width=3.5)))
            fig_ms.add_vline(x=annee_courante, line_dash="dot", line_color="#dc2626")
            fig_ms.update_layout(
                title=dict(text="Masse Salariale Nette — Chapitre 012 (k€)", y=0.97, x=0.0, xanchor="left"),
                xaxis_title=f"Exercice (ligne rouge = {annee_courante})",
                yaxis_title="k€",
                height=420,
                legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0),
                margin=dict(l=20, r=20, t=55, b=95),
            )
            st.plotly_chart(fig_ms, use_container_width=True)

        with col_g2:
            x_all = sorted(list(set(df_passe_present["annee"].tolist() + df_arbitre["annee"].tolist())))
            fig_abs = go.Figure()
            fig_abs.add_trace(go.Scatter(x=df_passe_present["annee"], y=df_passe_present["absenteisme_pct"], mode="lines+markers", name=f"Historique & {annee_courante}", line=dict(color="#1e293b", width=3)))
            fig_abs.add_trace(go.Scatter(x=df_plot_fe["annee"], y=df_plot_fe["absenteisme_pct"], mode="lines+markers", name="Fil de l'eau", line=dict(color="#ef4444", width=2.5, dash="dash")))
            fig_abs.add_trace(go.Scatter(x=df_plot_ar["annee"], y=df_plot_ar["absenteisme_pct"], mode="lines+markers", name="Scénario Arbitré", line=dict(color="#10b981", width=3.5)))
            fig_abs.add_trace(go.Scatter(x=x_all, y=[9.2] * len(x_all), mode="lines", name="Moyenne Strate (9,2 %)", line=dict(color="#f59e0b", width=2, dash="dot")))
            fig_abs.add_vline(x=annee_courante, line_dash="dot", line_color="#dc2626")
            fig_abs.update_layout(
                title=dict(text="Taux d'Absentéisme (%) vs Strate", y=0.97, x=0.0, xanchor="left"),
                xaxis_title=f"Exercice (ligne rouge = {annee_courante})",
                yaxis_title="%",
                height=420,
                legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0),
                margin=dict(l=20, r=20, t=55, b=95),
            )
            st.plotly_chart(fig_abs, use_container_width=True)

        st.subheader(f"3. Bilan d'arbitrage à horizon {an_fin}")
        cible_fin = df_arbitre.iloc[-1]
        cumul_eco = df_arbitre["economie_couts_caches_ke"].sum()
        ecart_ms = df_arbitre["chapitre_012_ke"].sum() - df_fil_eau["chapitre_012_ke"].sum()

        b1, b2, b3 = st.columns([1.2, 1.2, 1.6])
        with b1:
            st.metric("Écart cumulé Chap. 012 sur 5 ans", f"{ecart_ms:+,.0f} k€".replace(",", " "), f"{cible_fin['etp']} ETP en {an_fin}", delta_color="off")
            st.metric("Coûts cachés évités (cumul 5 ans)", f"{cumul_eco:+,.0f} k€".replace(",", " "))
        with b2:
            st.metric("Indice Marque Employeur (+5 ans)", f"{cible_fin['score_marque_emp']:.0f} / 100", f"{cible_fin['score_marque_emp'] - etat_courant['score_marque_emp']:+.0f} pts")
            st.metric("Indice RSE & Transition (+5 ans)", f"{cible_fin['score_rse']:.0f} / 100", f"{cible_fin['score_rse'] - etat_courant['score_rse']:+.0f} pts")
        with b3:
            st.info(
                f"**Synthèse d'arbitrage ({an_fin}) :**\n\n"
                f"Action sociale/PSC cible : **{oeuvres_cible} €/agent** • Formation cible : **{form_cible} %**. "
                f"Coûts cachés évités cumulés : **{cumul_eco:,.0f} k€** • Absentéisme projeté en {an_fin} : **{cible_fin['absenteisme_pct']} %**.".replace(",", " ")
            )

    else:
        st.title(f"⚙️ Atelier de Pilotage Opérationnel — {annee_courante}")
        if df_infra_courante.empty:
            st.warning("Aucune donnée mensuelle chargée pour cette structure. Utilisez la vue **📥 Importer mes fichiers** dans le menu de gauche.")
        else:
            liste_filieres = ["Toutes les filières"] + sorted(df_infra_courante["filiere"].dropna().unique().tolist())
            filiere_sel = st.selectbox("Filtrer le périmètre opérationnel :", liste_filieres)
            clause_where = "" if filiere_sel == "Toutes les filières" else f"WHERE filiere = '{filiere_sel.replace(chr(39), chr(39)*2)}'"

            kpis_op = con.execute(
                f"""
                SELECT
                    SUM(CASE WHEN mois <= 11 THEN depense_012_ke ELSE 0 END),
                    SUM(depense_012_ke),
                    SUM(budget_vote_ke),
                    SUM(CASE WHEN mois = (SELECT MAX(mois) FROM infra_courante) THEN postes_vacants_90j ELSE 0 END),
                    SUM(CASE WHEN mois = (SELECT MAX(mois) FROM infra_courante) THEN fins_cdd_30j ELSE 0 END),
                    SUM(CASE WHEN mois <= 11 THEN heures_sup ELSE 0 END)
                FROM infra_courante
                {clause_where}
                """
            ).fetchone()

            real_11m, att_12m, bud_12m, nb_vacants, nb_cdd, cumul_hsup = [float(x or 0) for x in kpis_op]
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Consommé Paie (à date)", f"{real_11m:,.0f} k€".replace(",", " "), f"{(real_11m/max(bud_12m,1))*100:.1f} % du voté", delta_color="off")
            k2.metric("Atterrissage vs Voté", f"{att_12m:,.0f} k€".replace(",", " "), f"{att_12m - bud_12m:+,.1f} k€".replace(",", " "), delta_color="inverse")
            k3.metric("Postes vacants > 90 j", f"{int(nb_vacants)} postes", f"{int(nb_cdd)} fins CDD sous 30 j", delta_color="inverse" if nb_vacants > 4 else "off")
            k4.metric("Heures sup. (à date)", f"{int(cumul_hsup):,} h".replace(",", " "))

            col_op1, col_op2 = st.columns(2)
            with col_op1:
                df_mensuel = con.execute(
                    f"""
                    SELECT mois, SUM(budget_vote_ke) AS budget_m, SUM(depense_012_ke) AS depense_m
                    FROM infra_courante {clause_where} GROUP BY mois ORDER BY mois
                    """
                ).df()
                fig_exec = go.Figure()
                fig_exec.add_trace(go.Scatter(x=df_mensuel["mois"], y=df_mensuel["budget_m"].cumsum(), mode="lines", name="Budget voté cumulé", line=dict(color="#94a3b8", dash="dash")))
                fig_exec.add_trace(go.Scatter(x=df_mensuel["mois"], y=df_mensuel["depense_m"].cumsum(), mode="lines+markers", name="Dépenses cumulées", line=dict(color="#0f766e", width=3)))
                fig_exec.update_layout(title="Exécution cumulée du Chapitre 012 (k€)", xaxis_title="Mois", height=350, margin=dict(l=20, r=20, t=50, b=20))
                st.plotly_chart(fig_exec, use_container_width=True)

            with col_op2:
                df_par_filiere = con.execute(
                    """
                    SELECT filiere, ROUND(AVG(absenteisme_pct), 2) AS abs_moyen,
                           ROUND((SUM(depense_012_ke) - SUM(budget_vote_ke)) / NULLIF(SUM(budget_vote_ke), 0) * 100, 2) AS derive_pct
                    FROM infra_courante GROUP BY filiere ORDER BY abs_moyen DESC
                    """
                ).df()
                colors = ["#dc2626" if x > 10.0 else ("#f59e0b" if x > 8.8 else "#10b981") for x in df_par_filiere["abs_moyen"]]
                fig_fil = go.Figure(
                    go.Bar(
                        x=df_par_filiere["abs_moyen"],
                        y=df_par_filiere["filiere"],
                        orientation="h",
                        marker_color=colors,
                        text=[f"{v}% ({d:+.1f}%)" for v, d in zip(df_par_filiere["abs_moyen"], df_par_filiere["derive_pct"])],
                        textposition="auto",
                    )
                )
                fig_fil.add_vline(x=9.2, line_dash="dot", line_color="#1e293b")
                fig_fil.update_layout(title="Absentéisme & Dérive Budgétaire par Filière", height=350, margin=dict(l=20, r=20, t=50, b=20))
                st.plotly_chart(fig_fil, use_container_width=True)

        st.subheader("📋 Registre des Plans d'Action Correctifs (Supabase)")
        liste_f_act = ["Technique & Voirie", "Animation, Enfance & Scolaire", "Administrative", "Médico-sociale (CCAS)", "Police Municipale", "Transverse / Direction"]
        col_tab, col_form = st.columns([1.8, 1.2])
        with col_form:
            with st.form("ajout_action_form", clear_on_submit=True):
                st.markdown("**➕ Nouvelle action opérationnelle**")
                f_cible = st.selectbox("Filière concernée", liste_f_act)
                ind_cible = st.selectbox("Indicateur ciblé", ["Absentéisme / AT", "Attractivité recrutement", "Dépassement Heures Sup", "Formation obligatoire", "Mobilité RSE"])
                libelle_act = st.text_input("Description de l'action")
                resp_act = st.text_input("Pilote", value="DRH / Chef de service")
                statut_act = st.selectbox("Statut", ["En cours", "À arbitrer DOB", "Validé CST"])
                if st.form_submit_button("Enregistrer sur Supabase") and libelle_act.strip():
                    ajouter_plan_action(f_cible, ind_cible, libelle_act.strip(), resp_act, statut_act, st.session_state["org_active"])
                    st.cache_data.clear()
                    st.success("Action sauvegardée !")
                    st.rerun()

        with col_tab:
            st.dataframe(lister_plans_action(st.session_state["org_active"]), use_container_width=True, hide_index=True)
