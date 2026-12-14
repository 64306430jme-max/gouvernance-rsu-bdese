import html
import duckdb
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from db_supabase import (
    COLONNES_HIST,
    COLONNES_INFRA,
    SECTEURS_ESS,
    SECTEURS_PRIVE,
    TAILLES_COLLECTIVITE,
    TAILLES_ESS,
    TAILLES_PRIVE,
    TRANCHES_ANCIENNETE,
    TYPES_STRUCTURE,
    ajouter_plan_action,
    charger_donnees_socle,
    enregistrer_historique_canonique,
    enregistrer_mensuel_canonique,
    lire_fichier_upload,
    lister_onglets_excel,
    lister_organisations,
    lister_plans_action,
    obtenir_referentiel_benchmark,
    preparer_dataframe_brut,
    suggerer_mapping,
)

# ==============================================================================
# 1. CONFIGURATION DE LA PAGE & IDENTITÉ ARCHETYPE RH
# ==============================================================================
st.set_page_config(
    page_title="ARCHETYPE RH — Gouvernance RSU / BDESE & Audit",
    page_icon="🏛️",
    layout="wide",
    initial_sidebar_state="expanded",
)
from auth_portail import exiger_connexion

utilisateur = exiger_connexion(plateforme_slug="archetype_rh", titre_plateforme="ARCHETYPE RH")
from db_supabase import afficher_panneau_admin_donnees
st.session_state["auth_est_admin"] = utilisateur["est_admin"]
afficher_panneau_admin_donnees(utilisateur)
st.markdown(
    """
    <style>
    .archetype-banner {
        background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 100%);
        color: #f8fafc;
        border: 1px solid #334155;
        border-radius: 12px;
        padding: 14px 20px;
        margin-bottom: 16px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
    }
    .archetype-tag {
        display: inline-block;
        background: rgba(56, 189, 248, 0.16);
        color: #7dd3fc;
        border: 1px solid rgba(125, 211, 252, 0.35);
        font-size: 0.72rem;
        font-weight: 700;
        letter-spacing: 0.08em;
        text-transform: uppercase;
        padding: 3px 9px;
        border-radius: 999px;
        margin-bottom: 4px;
    }
    .archetype-sub {
        font-size: 0.84rem;
        color: #cbd5e1;
    }
    .kpi-card {
        background-color: #ffffff;
        border: 1px solid #e2e8f0;
        border-top: 3px solid #1e3a5f;
        border-radius: 10px;
        padding: 16px;
        box-shadow: 0 1px 3px rgba(15,23,42,0.05);
        margin-bottom: 10px;
    }
    .kpi-title { font-size: 0.82rem; color: #64748b; font-weight: 600; text-transform: uppercase; }
    .kpi-value { font-size: 1.65rem; color: #0f172a; font-weight: 700; margin: 4px 0; }
    .kpi-sub { font-size: 0.82rem; color: #334155; }
    .badge-vert { background:#dcfce7; color:#166534; padding:3px 8px; border-radius:99px; font-weight:600; font-size:0.78rem; }
    .badge-orange { background:#fef3c7; color:#92400e; padding:3px 8px; border-radius:99px; font-weight:600; font-size:0.78rem; }
    .badge-rouge { background:#fee2e2; color:#991b1b; padding:3px 8px; border-radius:99px; font-weight:600; font-size:0.78rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def afficher_entete_archetype_rh(titre_vue: str, sous_titre: str) -> None:
    st.markdown(
        f"""
        <div class="archetype-banner">
            <div>
                <div class="archetype-tag">ARCHETYPE RH</div>
                <div style="font-size: 1.25rem; font-weight: 700; line-height: 1.25;">{html.escape(titre_vue)}</div>
                <div class="archetype-sub">{html.escape(sous_titre)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ==============================================================================
# 2. FONCTIONS MÉTIER : ÉTAT À DATE, FEUX TRICOLORES, PROJECTION & DIAGNOSTIC
# ==============================================================================
def fmt_fr(val: float, dec: int = 0) -> str:
    if dec == 0:
        return f"{val:,.0f}".replace(",", " ")
    return f"{val:,.{dec}f}".replace(",", " ").replace(".", ",")


def valeur_repere(df_ref: pd.DataFrame, code_ind: str, defaut: float) -> float:
    if df_ref.empty or code_ind not in df_ref["code"].values:
        return defaut
    return float(df_ref[df_ref["code"] == code_ind].iloc[0]["moyenne_strate"])


def evaluer_feu(code_ind: str, valeur: float, df_ref: pd.DataFrame) -> tuple[str, str, float, float]:
    if df_ref.empty or code_ind not in df_ref["code"].values:
        return '<span class="badge-orange">🟠 Repère indisponible</span>', "#d97706", 0.0, 0.0
    row = df_ref[df_ref["code"] == code_ind].iloc[0]
    moy = float(row["moyenne_strate"])
    ecart = valeur - moy

    if row["sens"] == "lower_better":
        if valeur <= float(row["seuil_vert"]):
            return '<span class="badge-vert">🟢 Conforme / Performant</span>', "#16a34a", ecart, moy
        elif valeur <= float(row["seuil_orange"]):
            return '<span class="badge-orange">🟠 Vigilance périmètre</span>', "#d97706", ecart, moy
        return '<span class="badge-rouge">🔴 Alerte gouvernance</span>', "#dc2626", ecart, moy
    else:
        if valeur >= float(row["seuil_vert"]):
            return '<span class="badge-vert">🟢 Conforme / Performant</span>', "#16a34a", ecart, moy
        elif valeur >= float(row["seuil_orange"]):
            return '<span class="badge-orange">🟠 Vigilance périmètre</span>', "#d97706", ecart, moy
        return '<span class="badge-rouge">🔴 Alerte gouvernance</span>', "#dc2626", ecart, moy


def generer_donnees_socle_ess_demo() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Jeu de démonstration ESS préchargé (profil structure ESS / ESUS ~92 ETP pour démo CDC)."""
    df_hist_ess = pd.DataFrame(
        [
            {"annee": 2022, "statut": "Historique", "etp": 82.0, "chapitre_012_ke": 3120.0, "absenteisme_pct": 8.40, "oeuvres_soc_eur": 510.0, "formation_pct": 1.45, "delai_recrut_j": 68.0, "turnover_pct": 11.4, "score_rse": 68.0, "score_marque_emp": 59.0},
            {"annee": 2023, "statut": "Historique", "etp": 85.5, "chapitre_012_ke": 3310.0, "absenteisme_pct": 8.90, "oeuvres_soc_eur": 540.0, "formation_pct": 1.55, "delai_recrut_j": 74.0, "turnover_pct": 12.1, "score_rse": 71.0, "score_marque_emp": 57.0},
            {"annee": 2024, "statut": "Historique", "etp": 88.0, "chapitre_012_ke": 3480.0, "absenteisme_pct": 9.30, "oeuvres_soc_eur": 575.0, "formation_pct": 1.60, "delai_recrut_j": 81.0, "turnover_pct": 12.6, "score_rse": 74.0, "score_marque_emp": 56.0},
            {"annee": 2025, "statut": "Historique", "etp": 90.0, "chapitre_012_ke": 3610.0, "absenteisme_pct": 9.10, "oeuvres_soc_eur": 600.0, "formation_pct": 1.68, "delai_recrut_j": 78.0, "turnover_pct": 11.9, "score_rse": 76.0, "score_marque_emp": 58.0},
        ]
    )

    poles_ess = [
        # (filiere, etp, budget_m, depenses_12m, abs_12m, vacants_12m, cdd_12m, hsup_12m)
        (
            "Accompagnement & Insertion",
            32.0,
            108.0,
            [109.2, 109.8, 108.9, 108.4, 108.1, 108.6, 109.5, 109.7, 108.5, 108.8, 109.1, 109.4],
            [9.6, 9.9, 9.2, 8.8, 8.5, 8.7, 9.1, 9.4, 8.6, 8.9, 9.3, 9.5],
            [2, 2, 2, 1, 1, 1, 2, 2, 1, 1, 1, 2],
            [1, 0, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1],
            [48, 52, 44, 40, 38, 42, 46, 48, 39, 41, 45, 50],
        ),
        (
            "Médico-social & Soins",
            28.0,
            98.0,
            [100.4, 101.1, 99.8, 99.2, 98.9, 99.5, 101.6, 102.0, 99.4, 99.9, 100.5, 100.8],
            [11.2, 11.5, 10.6, 10.1, 9.8, 10.2, 11.0, 11.4, 9.9, 10.3, 10.7, 10.9],
            [2, 2, 2, 2, 1, 1, 2, 2, 1, 1, 2, 2],
            [1, 1, 0, 1, 0, 1, 2, 1, 0, 1, 0, 1],
            [64, 68, 58, 54, 50, 55, 70, 72, 52, 56, 60, 62],
        ),
        (
            "Animation & Médiation",
            18.0,
            56.0,
            [55.8, 56.1, 55.9, 56.2, 56.4, 57.0, 58.2, 58.0, 56.1, 56.0, 56.2, 56.3],
            [7.8, 8.1, 7.4, 7.1, 6.9, 7.3, 7.6, 7.9, 7.0, 7.2, 7.5, 7.7],
            [1, 1, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1],
            [1, 0, 1, 0, 1, 1, 2, 1, 0, 0, 0, 1],
            [22, 24, 20, 22, 26, 32, 38, 36, 21, 20, 23, 25],
        ),
        (
            "Support & Direction",
            14.0,
            48.0,
            [47.9, 48.0, 48.0, 48.1, 48.0, 48.2, 48.1, 48.0, 48.1, 48.0, 48.1, 48.2],
            [5.4, 5.6, 5.1, 4.9, 4.8, 5.0, 5.2, 5.3, 4.9, 5.0, 5.2, 5.3],
            [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            [10, 12, 8, 8, 6, 8, 10, 9, 7, 8, 9, 11],
        ),
    ]

    lignes_mensuelles = []
    for mois_idx in range(12):
        for filiere, etp, bud_m, deps, abss, vacs, cdds, hsups in poles_ess:
            lignes_mensuelles.append(
                {
                    "annee": 2026,
                    "mois": mois_idx + 1,
                    "statut_mois": "Réalisé",
                    "filiere": filiere,
                    "etp": etp,
                    "budget_vote_ke": bud_m,
                    "depense_012_ke": deps[mois_idx],
                    "absenteisme_pct": abss[mois_idx],
                    "postes_vacants_90j": vacs[mois_idx],
                    "fins_cdd_30j": cdds[mois_idx],
                    "heures_sup": hsups[mois_idx],
                }
            )

    df_infra_ess = pd.DataFrame(lignes_mensuelles)
    return df_hist_ess, df_infra_ess


def consolider_etat_courant(con: duckdb.DuckDBPyConnection, annee_cible: int, df_hist: pd.DataFrame) -> dict:
    has_infra = con.execute("SELECT COUNT(*) FROM infra_courante").fetchone()[0] > 0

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
    socle_sal_pct: float,
    politique_sal_pct: float,
    taux_remplacement_pct: float,
    cible_oeuvres_soc_eur: float,
    cible_formation_pct: float,
    budget_rse_qvct_ke: float,
    poids_qvct: float = 0.32,
    poids_formation: float = 0.28,
    poids_social: float = 0.25,
    poids_non_rempl: float = 0.045,
    coeff_couts_caches: float = 0.0135,
    taux_depart_annuel: float = 0.042,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    an0 = int(etat_courant["annee"])
    annees = [an0 + i for i in range(1, 6)]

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
        fe_ms = fe_ms * (1 + socle_sal_pct / 100.0) + (fe_ms * 0.0025)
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

        departs = ar_etp * taux_depart_annuel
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
        surcharge_non_rempl = max(0.0, (95.0 - taux_remplacement_pct) * poids_non_rempl)

        inflexion_abs = (
            -(poids_formation * levier_form + poids_social * levier_social + poids_qvct * levier_qvct)
            + surcharge_non_rempl
            + 0.08
        )
        ar_abs = float(np.clip(ar_abs + inflexion_abs, 6.0, 15.0))

        pts_abs_evites = fe_abs - ar_abs
        economie_abs_ke = ar_ms_base * (pts_abs_evites * coeff_couts_caches)

        taux_evol_unitaire = (socle_sal_pct + politique_sal_pct) / 100.0
        ar_ms_base = ar_ms_base * ratio_etp * (1.0 + taux_evol_unitaire)
        ms_nette_totale = ar_ms_base + delta_oeuvres_ke + delta_form_ke + budget_rse_qvct_ke - economie_abs_ke

        score_rse_an = float(np.clip(etat_courant["score_rse"] + idx * (1.1 + budget_rse_qvct_ke / 28.0), 30.0, 96.0))
        score_marque_an = float(
            np.clip(
                etat_courant["score_marque_emp"]
                + idx
                - (politique_sal_pct * 1.6 + levier_social * 2.8 + levier_form * 2.0 - surcharge_non_rempl * 2.5),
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


def construire_tableau_comparatif_irp(etat: dict, df_ref: pd.DataFrame, cible_fin: pd.Series, an_fin: int) -> pd.DataFrame:
    r_abs = valeur_repere(df_ref, "absenteisme", 9.8)
    r_form = valeur_repere(df_ref, "formation_pct", 1.25)
    r_oeuv = valeur_repere(df_ref, "oeuvres_soc", 690.0)
    r_del = valeur_repere(df_ref, "delai_recrut", 84.0)
    r_turn = valeur_repere(df_ref, "turnover", 9.5)
    r_marq = valeur_repere(df_ref, "marque_emp", 62.0)
    r_rse = valeur_repere(df_ref, "score_rse", 56.0)

    lignes = [
        ("Taux d'absentéisme (%)", f"{etat['absenteisme_pct']:.2f} %", f"{r_abs:.1f} %", f"{etat['absenteisme_pct'] - r_abs:+.2f} pt", f"{cible_fin['absenteisme_pct']:.2f} %"),
        ("Effort de formation (% MS)", f"{etat['formation_pct']:.2f} %", f"{r_form:.2f} %", f"{etat['formation_pct'] - r_form:+.2f} pt", f"{cible_fin['formation_pct']:.2f} %"),
        ("Budget œuvres sociales / action sociale (€/pers.)", f"{etat['oeuvres_soc_eur']:.0f} €", f"{r_oeuv:.0f} €", f"{etat['oeuvres_soc_eur'] - r_oeuv:+.0f} €", f"{cible_fin['oeuvres_soc_eur']:.0f} €"),
        ("Délai moyen de recrutement (jours)", f"{etat['delai_recrut_j']:.0f} j", f"{r_del:.0f} j", f"{etat['delai_recrut_j'] - r_del:+.0f} j", f"{cible_fin['delai_recrut_j']:.0f} j"),
        ("Turnover annuel (%)", f"{etat['turnover_pct']:.1f} %", f"{r_turn:.1f} %", f"{etat['turnover_pct'] - r_turn:+.1f} pt", f"{cible_fin['turnover_pct']:.1f} %"),
        ("Indice Marque Employeur (/100)", f"{etat['score_marque_emp']:.0f} / 100", f"{r_marq:.0f} / 100", f"{etat['score_marque_emp'] - r_marq:+.0f} pts", f"{cible_fin['score_marque_emp']:.0f} / 100"),
        ("Score RSE & Transition (/100)", f"{etat['score_rse']:.0f} / 100", f"{r_rse:.0f} / 100", f"{etat['score_rse'] - r_rse:+.0f} pts", f"{cible_fin['score_rse']:.0f} / 100"),
    ]
    return pd.DataFrame(
        lignes,
        columns=[
            "Indicateur",
            f"Structure ({int(etat['annee'])})",
            "Repère sélectionné",
            "Écart vs repère",
            f"Scénario Arbitré ({an_fin})",
        ],
    )


def construire_textes_diagnostic(
    org_id: str,
    libelle_ref: str,
    anciennete: str,
    moy_abs_ref: float,
    annee_courante: int,
    etat: dict,
    df_passe: pd.DataFrame,
    df_fil_eau: pd.DataFrame,
    df_arbitre: pd.DataFrame,
    oeuvres_cible: float,
    form_cible: float,
    budget_rse_ke: float,
    coeff_couts_caches: float,
    df_filiere_diag: pd.DataFrame | None = None,
) -> dict:
    an_fin = annee_courante + 5
    cible_fin = df_arbitre.iloc[-1]
    cumul_eco = float(df_arbitre["economie_couts_caches_ke"].sum())
    ecart_ms_cum = float(df_arbitre["chapitre_012_ke"].sum() - df_fil_eau["chapitre_012_ke"].sum())
    ecart_abs_ref = float(etat["absenteisme_pct"] - moy_abs_ref)

    tendance_abs = (
        f"À date ({annee_courante}), le taux d'absentéisme est de {etat['absenteisme_pct']:.2f} %, "
        f"soit {ecart_abs_ref:+.2f} point(s) par rapport au repère « {libelle_ref} » ({moy_abs_ref:.1f} %)."
    )
    if len(df_passe) >= 2:
        delta_abs_hist = float(df_passe.iloc[-1]["absenteisme_pct"]) - float(df_passe.iloc[0]["absenteisme_pct"])
        tendance_abs += f" Sur la période {int(df_passe.iloc[0]['annee'])}–{annee_courante}, l'évolution cumulée est de {delta_abs_hist:+.2f} point(s)."

    nuance_anc = {
        "Jeune structure (< 5 ans)": "Structure récente (< 5 ans) : les variations d'effectifs, de masse salariale et de structuration RH/RSE reflètent souvent une montée en charge plutôt qu'un déséquilibre installé.",
        "Structure mature / ancienne (15 ans et +)": "Structure ancienne (15 ans et +) : le poids de l'ancienneté, de la pyramide des âges et des régimes acquis pèse davantage sur la dynamique salariale, la prévention de l'usure et le renouvellement des compétences.",
    }.get(
        anciennete,
        "Structure établie (5–15 ans) : lecture équilibrée des tendances de masse salariale, d'absentéisme et d'attractivité.",
    )

    texte_filiere = ""
    if df_filiere_diag is not None and not df_filiere_diag.empty:
        pire = df_filiere_diag.iloc[0]
        texte_filiere = (
            f"Périmètre le plus sollicité : {pire['filiere']} (absentéisme moyen {pire['abs_moyen']:.2f} %, "
            f"écart budgétaire {pire['derive_pct']:+.2f} %)."
        )

    return {
        "an_fin": an_fin,
        "cible_fin": cible_fin,
        "cumul_eco": cumul_eco,
        "ecart_ms_cum": ecart_ms_cum,
        "tendance_abs": tendance_abs,
        "nuance_anc": nuance_anc,
        "texte_filiere": texte_filiere,
    }


def generer_rapport_html_imprimable(
    org_id: str,
    libelle_ref: str,
    annee_courante: int,
    etat: dict,
    diag: dict,
    oeuvres_cible: float,
    form_cible: float,
    budget_rse_ke: float,
    coeff_couts_caches: float,
    df_comp: pd.DataFrame,
) -> str:
    an_fin = diag["an_fin"]
    cible_fin = diag["cible_fin"]

    rows_html = []
    for _, r in df_comp.iterrows():
        cells = "".join(f"<td>{html.escape(str(v))}</td>" for v in r.values)
        rows_html.append(f"<tr>{cells}</tr>")
    th_html = "".join(f"<th>{html.escape(str(c))}</th>" for c in df_comp.columns)
    table_html = f"<table><thead><tr>{th_html}</tr></thead><tbody>{''.join(rows_html)}</tbody></table>"

    filiere_li = f"<li><strong>Point de vigilance opérationnel :</strong> {html.escape(diag['texte_filiere'])}</li>" if diag["texte_filiere"] else ""

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>ARCHETYPE RH — Compte-rendu IRP / Gouvernance — {html.escape(org_id)}</title>
<style>
  body {{ font-family: Arial, sans-serif; color: #111827; margin: 28px; line-height: 1.5; }}
  .brand {{ font-size: 11px; font-weight: bold; letter-spacing: 0.08em; color: #1e3a5f; text-transform: uppercase; margin-bottom: 4px; }}
  h1 {{ font-size: 20px; margin-bottom: 4px; color: #0f172a; }}
  .meta {{ font-size: 13px; color: #475569; margin-bottom: 18px; }}
  h2 {{ font-size: 15px; margin-top: 22px; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; color: #1e293b; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: bold; }}
  .print-btn {{ background: #1e3a5f; color: #fff; border: none; padding: 9px 14px; border-radius: 6px; cursor: pointer; font-size: 13px; margin-bottom: 16px; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 12px; }} }}
</style>
</head>
<body>
  <div class="no-print">
    <button class="print-btn" onclick="window.print()">🖨️ Imprimer / Enregistrer en PDF</button>
  </div>
  <div class="brand">ARCHETYPE RH</div>
  <h1>Compte-rendu de Gouvernance &amp; Dialogue Social (IRP)</h1>
  <div class="meta">
    Structure : <strong>{html.escape(org_id)}</strong> | Repère : <strong>{html.escape(libelle_ref)}</strong> | Exercice : <strong>{annee_courante}</strong> | Horizon : <strong>{annee_courante + 1}–{an_fin}</strong>
  </div>

  <h2>1. Constats factuels ({annee_courante})</h2>
  <ul>
    <li><strong>Masse salariale / Charges de personnel :</strong> atterrissage estimé à <strong>{fmt_fr(etat['chapitre_012_ke'])} k€</strong> pour <strong>{etat['etp']} ETP</strong> (écart vs budget voté : <strong>{etat['derapage_012_pct']:+.2f} %</strong> sur {fmt_fr(etat['budget_vote_ke'])} k€).</li>
    <li><strong>Santé au travail &amp; absentéisme :</strong> {html.escape(diag['tendance_abs'])}</li>
    <li><strong>Formation, œuvres sociales &amp; RSE :</strong> effort de formation <strong>{etat['formation_pct']:.2f} %</strong>, budget œuvres sociales/action sociale <strong>{etat['oeuvres_soc_eur']:.0f} €/pers.</strong>, délai recrutement <strong>{etat['delai_recrut_j']:.0f} j</strong>, turnover <strong>{etat['turnover_pct']:.1f} %</strong>, marque employeur <strong>{etat['score_marque_emp']:.0f}/100</strong>, score RSE <strong>{etat['score_rse']:.0f}/100</strong>.</li>
    {filiere_li}
  </ul>

  <h2>2. Tableau de confrontation aux repères et projection {an_fin}</h2>
  {table_html}

  <h2>3. Analyse croisée et nuance d'ancienneté</h2>
  <p>{html.escape(diag['nuance_anc'])}</p>
  <p>L'absentéisme, les délais de recrutement, le turnover et les heures supplémentaires doivent être lus ensemble : la vacance de postes ou la prolongation d'arrêts reporte la charge sur les équipes en place et entretient la tension organisationnelle.</p>

  <h2>4. Scénario arbitré ({an_fin}) et points d'échange avec les IRP</h2>
  <p><strong>Hypothèses retenues :</strong> budget œuvres sociales/action sociale cible <strong>{oeuvres_cible:.0f} €/pers.</strong>, formation cible <strong>{form_cible:.2f} %</strong>, budget prévention/QVCT/RSE <strong>{budget_rse_ke:.0f} k€/an</strong>, coefficient de coûts cachés <strong>{coeff_couts_caches:.4f}</strong> ({coeff_couts_caches*100:.2f} % de masse salariale par point évité).</p>
  <p><strong>Impact net sur 5 ans :</strong> écart cumulé de <strong>{fmt_fr(diag['ecart_ms_cum'])} k€</strong> vs Fil de l'eau, avec <strong>{fmt_fr(diag['cumul_eco'])} k€</strong> de coûts cachés évités (estimation paramétrique à ajuster selon les coûts réels de remplacement). À horizon {an_fin}, l'absentéisme projeté est de <strong>{cible_fin['absenteisme_pct']:.2f} %</strong>, la marque employeur de <strong>{cible_fin['score_marque_emp']:.0f}/100</strong> et le score RSE de <strong>{cible_fin['score_rse']:.0f}/100</strong>.</p>
  <ol>
    <li>Identifier en instance (CST / CSE / Gouvernance) les périmètres prioritaires pour la prévention QVCT et l'organisation du travail.</li>
    <li>Débattre de l'arbitrage pluriannuel entre investissement humain (formation, prévention, œuvres sociales) et maîtrise de la masse salariale nette.</li>
    <li>Recaler si nécessaire les hypothèses de coûts cachés et d'impact à partir des données internes de la structure.</li>
  </ol>
</body>
</html>"""


def generer_texte_md_propre(
    org_id: str,
    libelle_ref: str,
    annee_courante: int,
    etat: dict,
    diag: dict,
    oeuvres_cible: float,
    form_cible: float,
    budget_rse_ke: float,
    coeff_couts_caches: float,
    df_comp: pd.DataFrame,
) -> str:
    an_fin = diag["an_fin"]
    cible_fin = diag["cible_fin"]
    lines = [
        f"# ARCHETYPE RH — Compte-rendu de Gouvernance & Dialogue Social (IRP) — {org_id}",
        f"- Repère : {libelle_ref}",
        f"- Exercice de référence : {annee_courante} | Horizon : {annee_courante + 1}–{an_fin}",
        "",
        "## 1. Constats factuels",
        f"- Masse salariale / Charges de personnel : {fmt_fr(etat['chapitre_012_ke'])} k€ pour {etat['etp']} ETP (écart vs budget voté : {etat['derapage_012_pct']:+.2f} % sur {fmt_fr(etat['budget_vote_ke'])} k€).",
        f"- Santé au travail & absentéisme : {diag['tendance_abs']}",
        f"- Formation, œuvres sociales & RSE : formation {etat['formation_pct']:.2f} %, œuvres sociales/action sociale {etat['oeuvres_soc_eur']:.0f} €/pers., délai recrutement {etat['delai_recrut_j']:.0f} j, turnover {etat['turnover_pct']:.1f} %, marque employeur {etat['score_marque_emp']:.0f}/100, score RSE {etat['score_rse']:.0f}/100.",
    ]
    if diag["texte_filiere"]:
        lines.append(f"- Point de vigilance opérationnel : {diag['texte_filiere']}")

    lines.extend(["", "## 2. Synthèse chiffrée"])
    for _, r in df_comp.iterrows():
        lines.append(f"- {r.iloc[0]} : {r.iloc[1]} (Repère : {r.iloc[2]} | Écart : {r.iloc[3]} | Projection {an_fin} : {r.iloc[4]})")

    lines.extend([
        "",
        "## 3. Analyse croisée & Nuance d'ancienneté",
        f"- {diag['nuance_anc']}",
        "- Les indicateurs d'absentéisme, de délais de recrutement, de turnover et d'heures supplémentaires doivent être analysés conjointement.",
        "",
        "## 4. Scénario arbitré & Points d'échange IRP",
        f"- Paramètres : œuvres sociales/action sociale cible {oeuvres_cible:.0f} €/pers., formation cible {form_cible:.2f} %, prévention/QVCT/RSE {budget_rse_ke:.0f} k€/an, coefficient coûts cachés {coeff_couts_caches:.4f}.",
        f"- Résultats à 5 ans : écart cumulé de masse salariale de {fmt_fr(diag['ecart_ms_cum'])} k€ vs Fil de l'eau, {fmt_fr(diag['cumul_eco'])} k€ de coûts cachés évités (estimation paramétrique), absentéisme projeté {cible_fin['absenteisme_pct']:.2f} % en {an_fin}.",
    ])
    return "\n".join(lines)


def afficher_bloc_pedagogique_et_normes():
    with st.expander("📚 Cadre pédagogique : définitions des ratios, repères et cohérence des hypothèses"):
        st.markdown(
            """
- **Masse salariale :** total des rémunérations, régimes/primes et cotisations/charges sociales. En projection, elle évolue selon le socle salarial, la politique salariale et le ratio d'effectif (ETP). À suivre au regard des recettes/marges et des arbitrages budgétaires (DOB / BDESE).
- **Taux d'absentéisme :** ratio des jours d'absence (maladie, AT/MP, parentalité) sur les jours théoriques travaillés, exprimé en %. À confronter aux repères de taille/secteur et à croiser avec la durée des arrêts, le turnover et l'ancienneté.
- **Effort de formation :** part des dépenses de formation (hors cotisations obligatoires) dans la masse salariale (%), en lien avec le plan de développement des compétences / plan de formation et les instances (CST / CSE).
- **Budget des œuvres sociales / action sociale :** enveloppe consacrée aux œuvres sociales, action sociale, prestations ou participation santé/prévoyance, suivie en montant global (`k€`) et par personne (`€/pers.`).
- **Égalité professionnelle Femmes / Hommes :** suivi distinct de l'égalité F/H (index égalité, écarts de rémunération, accès aux postes et promotions), séparé de la RSE globale et de la marque employeur.
- **Stabilité de l'emploi & Accidents du travail/service :** suivis séparément pour distinguer la sécurisation des contrats/postes (`CDI / Titulaires`) de la sinistralité professionnelle (`AT / AS`).
            """
        )
        st.markdown(
            """
            **Cohérence et limites des hypothèses de simulation :**
- Les travaux sur la santé au travail (ANACT, DARES) montrent l'importance de l'organisation du travail, de la prévention/QVCT, de la formation et de la charge d'équipe face aux absences et au non-remplacement.
- Les études sur les coûts cachés de l'absentéisme soulignent que l'absence génère aussi des coûts indirects (remplacements, heures supplémentaires, désorganisation). Le coefficient par défaut de **0,0135** (~1,35 % de masse salariale par point évité) est un ordre de grandeur prudent, mais reste une hypothèse paramétrique que le DRH peut ajuster dans **⚙️ Hypothèses du modèle (DRH)** selon les spécificités de sa structure.
            """
        )


def csv_modele_historique() -> bytes:
    df_sample = pd.DataFrame(
        [
            {"annee": 2022, "statut": "Historique", "etp": 82.0, "chapitre_012_ke": 3120.0, "absenteisme_pct": 8.4, "oeuvres_soc_eur": 510.0, "formation_pct": 1.45, "delai_recrut_j": 68.0, "turnover_pct": 11.4, "score_rse": 68.0, "score_marque_emp": 59.0},
            {"annee": 2023, "statut": "Historique", "etp": 85.5, "chapitre_012_ke": 3310.0, "absenteisme_pct": 8.9, "oeuvres_soc_eur": 540.0, "formation_pct": 1.55, "delai_recrut_j": 74.0, "turnover_pct": 12.1, "score_rse": 71.0, "score_marque_emp": 57.0},
        ]
    )
    return df_sample.to_csv(index=False, sep=";").encode("utf-8-sig")


def csv_modele_mensuel() -> bytes:
    df_sample = pd.DataFrame(
        [
            {"annee": 2026, "mois": 1, "statut_mois": "Réalisé", "filiere": "Accompagnement & Insertion", "etp": 32.0, "budget_vote_ke": 108.0, "depense_012_ke": 109.2, "absenteisme_pct": 9.6, "postes_vacants_90j": 2, "fins_cdd_30j": 1, "heures_sup": 48},
            {"annee": 2026, "mois": 2, "statut_mois": "Réalisé", "filiere": "Médico-social & Soins", "etp": 28.0, "budget_vote_ke": 98.0, "depense_012_ke": 101.1, "absenteisme_pct": 11.5, "postes_vacants_90j": 2, "fins_cdd_30j": 1, "heures_sup": 68},
        ]
    )
    return df_sample.to_csv(index=False, sep=";").encode("utf-8-sig")


# ==============================================================================
# 3. SÉLECTION D'ORGANISATION, REPÈRES SECTORIELS & CHARGEMENT DONNÉES
# ==============================================================================
if "org_active" not in st.session_state:
    st.session_state["org_active"] = "demo_ess_cdc"

liste_orgs = lister_organisations()
for org_demo in ["demo_ess_cdc", "demo_val_d_ille"]:
    if org_demo not in liste_orgs:
        liste_orgs.append(org_demo)

with st.sidebar:
    st.markdown("### ARCHETYPE RH")
    st.caption("Gouvernance sociale, RSU / BDESE & Audit")
    st.divider()
    st.markdown("### 🏛️ Périmètre & Navigation")
    org_choisie = st.selectbox(
        "Structure active",
        options=liste_orgs,
        index=liste_orgs.index(st.session_state["org_active"]),
    )
    st.session_state["org_active"] = org_choisie

    mode_vue = st.radio(
        "Vue active",
        options=[
            "🧭 Gouvernance Stratégique",
            "⚙️ Pilotage Opérationnel",
            "📸 Arrêt sur image (12 mois)",
            "📥 Importer mes fichiers",
        ],
        index=0,
    )

    st.divider()
    st.markdown("### 📊 Confrontation aux repères")
    idx_type_defaut = (
        TYPES_STRUCTURE.index("Structure ESS")
        if ("ess" in org_choisie.lower() and "Structure ESS" in TYPES_STRUCTURE)
        else 0
    )
    type_struct = st.selectbox("Type de structure", options=TYPES_STRUCTURE, index=idx_type_defaut)

    taille_coll_sel = TAILLES_COLLECTIVITE[1]
    secteur_ess_sel = SECTEURS_ESS[0]
    taille_ess_sel = TAILLES_ESS[1]
    secteur_prive_sel = SECTEURS_PRIVE[0]
    taille_prive_sel = TAILLES_PRIVE[1]

    if type_struct == "Collectivité territoriale":
        taille_coll_sel = st.selectbox("Taille / Strate de la collectivité", options=TAILLES_COLLECTIVITE, index=1)
    elif type_struct == "Structure ESS":
        secteur_ess_sel = st.selectbox("Secteur d'activité ESS", options=SECTEURS_ESS, index=0)
        if secteur_ess_sel == "Autres (Moyenne ESS)":
            st.caption("ℹ️ Moyenne ESS par défaut : à réserver aux structures hors secteurs listés.")
        taille_ess_sel = st.selectbox("Taille de la structure ESS", options=TAILLES_ESS, index=1)
    else:
        secteur_prive_sel = st.selectbox("Secteur d'activité (Entreprise)", options=SECTEURS_PRIVE, index=0)
        if secteur_prive_sel == "Autres (Moyenne Entreprises)":
            st.caption("ℹ️ Moyenne entreprises par défaut : à réserver aux secteurs non listés.")
        taille_prive_sel = st.selectbox("Taille de l'entreprise", options=TAILLES_PRIVE, index=1)

    anciennete_sel = st.selectbox("Ancienneté de la structure", options=TRANCHES_ANCIENNETE, index=0)

df_ref, libelle_ref = obtenir_referentiel_benchmark(
    type_struct,
    taille_coll=taille_coll_sel,
    secteur_ess=secteur_ess_sel,
    taille_ess=taille_ess_sel,
    secteur_prive=secteur_prive_sel,
    taille_prive=taille_prive_sel,
    anciennete=anciennete_sel,
)
moy_abs_ref = valeur_repere(df_ref, "absenteisme", 9.8)
moy_delai_ref = valeur_repere(df_ref, "delai_recrut", 84.0)
moy_turnover_ref = valeur_repere(df_ref, "turnover", 9.5)
moy_egalite_ref = valeur_repere(df_ref, "egalite_fh", 76.0)
moy_emploi_stable_ref = valeur_repere(df_ref, "emploi_stable", 84.0)
moy_oeuvres_ref = valeur_repere(df_ref, "oeuvres_soc", 690.0)
moy_form_ref = valeur_repere(df_ref, "formation_pct", 1.25)

df_hist_raw, df_infra_all = charger_donnees_socle(st.session_state["org_active"])
if st.session_state["org_active"] == "demo_ess_cdc" and df_hist_raw.empty and df_infra_all.empty:
    df_hist_raw, df_infra_all = generer_donnees_socle_ess_demo()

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

est_public = type_struct == "Collectivité territoriale"
lbl_ms = "Masse Salariale — Chap. 012" if est_public else "Masse Salariale / Charges personnel"
lbl_socle = "GVT & mesures nationales (socle %/an)" if est_public else "Socle / Glissement salarial (%/an)"
lbl_pol_sal = "Politique salariale / RIFSEEP (%/an)" if est_public else "Politique salariale / NAO (%/an)"
lbl_avantages = "Budget œuvres sociales / action sociale (+5 ans, €/agent)" if est_public else "Budget œuvres sociales / action sociale (+5 ans, €/pers.)"
lbl_perimetre = "Filière" if est_public else "Service / Pôle"
lbl_emploi_stable = "Part titulaires / CDI (%)" if est_public else "Part CDI (%)"


# ==============================================================================
# 4. VUE 3 : IMPORT DE FICHIERS BRUTS (CSV, EXCEL AVEC ONGLET, WORD .DOCX)
# ==============================================================================
if "Importer" in mode_vue:
    afficher_entete_archetype_rh(
        "Import de Fichiers Bruts (Historique RSU/BDESE & Suivi Mensuel)",
        f"Structure cible : {st.session_state['org_active']} • Formats CSV, Excel (.xlsx/.xls multi-onglets) et Word (.docx)",
    )

    col_org1, col_org2 = st.columns([1.5, 1.5])
    with col_org1:
        nouvelle_org = st.text_input(
            "Identifiant de la structure cible (ex. : `commune_chateaugiron` ou `asso_bretagne`)",
            value=st.session_state["org_active"],
        ).strip().lower().replace(" ", "_")
    with col_org2:
        st.markdown("<br>", unsafe_allow_html=True)
        st.caption(f"Structure cible : **`{nouvelle_org or 'non défini'}`**")

    st.divider()
    tab_hist, tab_mens = st.tabs([
        "📊 1. Historique Annuel brut (RSU / BDESE)",
        "🗓️ 2. Suivi Mensuel brut (Paie / DSN / Services)",
    ])

    with tab_hist:
        st.download_button("⬇️ Télécharger un exemple CSV — Historique Annuel", data=csv_modele_historique(), file_name="exemple_historique_rsu_bdese.csv", mime="text/csv")
        up_hist = st.file_uploader(
            "Déposer un fichier Historique Annuel brut (.csv, .xlsx, .xls, .docx)",
            type=["csv", "xlsx", "xls", "docx"],
            key="up_hist",
        )

        if up_hist is not None and nouvelle_org:
            try:
                onglets_h = lister_onglets_excel(up_hist)
                onglet_choisi_h = None
                if len(onglets_h) > 1:
                    onglet_choisi_h = st.selectbox("Onglet Excel à importer (Historique)", options=onglets_h, key="sel_onglet_h")
                elif len(onglets_h) == 1:
                    onglet_choisi_h = onglets_h[0]

                df_brut_h = lire_fichier_upload(up_hist, sheet_name=onglet_choisi_h)
                st.dataframe(df_brut_h.head(8), use_container_width=True, hide_index=True)

                sugg_h = suggerer_mapping(df_brut_h, mode="historique")
                options_cols_h = ["-- Aucune / Valeur par défaut --"] + list(df_brut_h.columns)
                mapping_h: dict[str, str | None] = {}

                cols_cibles_h = COLONNES_HIST + ["budget_formation_ke", "budget_action_sociale_ke", "jours_absence", "jours_theoriques"]
                grille_h = st.columns(3)
                for idx_c, cible in enumerate(cols_cibles_h):
                    def_val = sugg_h.get(cible)
                    def_idx = options_cols_h.index(def_val) if def_val in options_cols_h else 0
                    sel = grille_h[idx_c % 3].selectbox(f"Champ cible : `{cible}`", options_cols_h, index=def_idx, key=f"mh_{cible}")
                    mapping_h[cible] = None if sel == "-- Aucune / Valeur par défaut --" else sel

                df_canon_h, journal_h = preparer_dataframe_brut(df_brut_h, mapping_h, mode="historique")
                if journal_h:
                    st.info("Conversions automatiques : " + " | ".join(journal_h))
                st.dataframe(df_canon_h, use_container_width=True, hide_index=True)

                if st.button("✅ Valider et enregistrer l'Historique dans Supabase", type="primary", key="btn_save_hist"):
                    nb = enregistrer_historique_canonique(df_canon_h, nouvelle_org)
                    st.session_state["org_active"] = nouvelle_org
                    st.cache_data.clear()
                    st.success(f"{nb} ligne(s) d'historique enregistrée(s) pour {nouvelle_org}.")
                    st.rerun()
            except Exception as e:
                st.error(f"Erreur lors du traitement du fichier : {e}")

    with tab_mens:
        st.download_button("⬇️ Télécharger un exemple CSV — Suivi Mensuel", data=csv_modele_mensuel(), file_name="exemple_suivi_mensuel.csv", mime="text/csv")
        up_mens = st.file_uploader(
            "Déposer un fichier Suivi Mensuel brut (.csv, .xlsx, .xls, .docx)",
            type=["csv", "xlsx", "xls", "docx"],
            key="up_mens",
        )

        if up_mens is not None and nouvelle_org:
            try:
                onglets_m = lister_onglets_excel(up_mens)
                onglet_choisi_m = None
                if len(onglets_m) > 1:
                    onglet_choisi_m = st.selectbox("Onglet Excel à importer (Suivi Mensuel)", options=onglets_m, key="sel_onglet_m")
                elif len(onglets_m) == 1:
                    onglet_choisi_m = onglets_m[0]

                df_brut_m = lire_fichier_upload(up_mens, sheet_name=onglet_choisi_m)
                st.dataframe(df_brut_m.head(8), use_container_width=True, hide_index=True)

                sugg_m = suggerer_mapping(df_brut_m, mode="mensuel")
                options_cols_m = ["-- Aucune / Valeur par défaut --"] + list(df_brut_m.columns)
                mapping_m: dict[str, str | None] = {}

                cols_cibles_m = COLONNES_INFRA + ["jours_absence", "jours_theoriques"]
                grille_m = st.columns(3)
                for idx_c, cible in enumerate(cols_cibles_m):
                    def_val = sugg_m.get(cible)
                    def_idx = options_cols_m.index(def_val) if def_val in options_cols_m else 0
                    sel = grille_m[idx_c % 3].selectbox(f"Champ cible : `{cible}`", options_cols_m, index=def_idx, key=f"mm_{cible}")
                    mapping_m[cible] = None if sel == "-- Aucune / Valeur par défaut --" else sel

                df_canon_m, journal_m = preparer_dataframe_brut(df_brut_m, mapping_m, mode="mensuel")
                if journal_m:
                    st.info("Conversions automatiques : " + " | ".join(journal_m))
                st.dataframe(df_canon_m.head(20), use_container_width=True, hide_index=True)

                if st.button("✅ Valider et enregistrer le Suivi Mensuel dans Supabase", type="primary", key="btn_save_mens"):
                    nb = enregistrer_mensuel_canonique(df_canon_m, nouvelle_org)
                    st.session_state["org_active"] = nouvelle_org
                    st.cache_data.clear()
                    st.success(f"{nb} ligne(s) mensuelle(s) enregistrée(s) pour {nouvelle_org}.")
                    st.rerun()
            except Exception as e:
                st.error(f"Erreur lors du traitement du fichier : {e}")


# ==============================================================================
# 4B. VUE ARRÊT SUR IMAGE ANNUEL (12 MOIS ÉCOULÉS — CONSULTATIONS & AUDIT CDC)
# ==============================================================================
elif "Arrêt sur image" in mode_vue:
    afficher_entete_archetype_rh(
        "Arrêt sur image annuel (12 mois écoulés — Consultations & Audit)",
        f"Structure : {st.session_state['org_active']} • Repère : {libelle_ref} • Ancienneté : {anciennete_sel}",
    )
    afficher_bloc_pedagogique_et_normes()

    annees_dispos = (
        sorted([int(a) for a in df_infra_all["annee"].dropna().unique()], reverse=True)
        if (not df_infra_all.empty and "annee" in df_infra_all.columns)
        else []
    )

    form_socle = 0.90 if df_hist.empty else float(df_hist.sort_values("annee").iloc[-1].get("formation_pct", 0.90))
    oeuv_socle = 605.0 if df_hist.empty else float(df_hist.sort_values("annee").iloc[-1].get("oeuvres_soc_eur", 605.0))
    emp_socle = 52.0 if df_hist.empty else float(df_hist.sort_values("annee").iloc[-1].get("score_marque_emp", 52.0))
    rse_socle = 59.0 if df_hist.empty else float(df_hist.sort_values("annee").iloc[-1].get("score_rse", 59.0))

    col_ctx1, col_ctx2 = st.columns([1.2, 1.8])
    with col_ctx1:
        if annees_dispos:
            annee_arret = st.selectbox("Exercice / période de 12 mois", options=annees_dispos, index=0)
        else:
            annee_arret = annee_courante
    with col_ctx2:
        cadre_audit = st.selectbox(
            "Cadre de l'arrêt sur image",
            options=[
                "Consultation annuelle (RSU / BDESE / Instances)",
                "Audit de soutenabilité RH & Masse salariale (CDC)",
                "Revue annuelle opérateur / projet territorial",
            ],
            index=0,
        )

    st.markdown("**Indicateurs annuels complémentaires (saisis ou vérifiés pour l'exercice)**")
    p1, p2, p3, p4 = st.columns(4)
    with p1:
        part_emploi_stable = st.number_input(lbl_emploi_stable, min_value=0.0, max_value=100.0, value=82.0, step=1.0)
    with p2:
        nb_at_annuel = st.number_input("Accidents du travail / service (nb/an)", min_value=0, max_value=500, value=6, step=1)
    with p3:
        score_egalite_fh = st.number_input("Index / Score Égalité F/H (/100)", min_value=0.0, max_value=100.0, value=78.0, step=1.0)
    with p4:
        oeuv_eur_annuel = st.number_input("Œuvres sociales / action sociale (€/pers.)", min_value=0.0, max_value=5000.0, value=float(oeuv_socle), step=10.0)

    if annees_dispos:
        df_arret = df_infra_all[df_infra_all["annee"] == annee_arret].copy()
        nb_mois_couverts = int(df_arret["mois"].nunique()) if "mois" in df_arret.columns else 0

        if nb_mois_couverts < 12:
            st.warning(
                f"Périmètre partiel : l'exercice {annee_arret} comporte {nb_mois_couverts} mois renseigné(s) sur 12. "
                "L'arrêt sur image consolide les mois disponibles à ce stade."
            )

        budget_12m = float(df_arret["budget_vote_ke"].sum()) if "budget_vote_ke" in df_arret.columns else 0.0
        depense_12m = float(df_arret["depense_012_ke"].sum()) if "depense_012_ke" in df_arret.columns else 0.0
        hsup_12m = float(df_arret["heures_sup"].sum()) if "heures_sup" in df_arret.columns else 0.0
        vacants_12m = float(df_arret["postes_vacants_90j"].max()) if "postes_vacants_90j" in df_arret.columns else 0.0
        cdd_12m = float(df_arret["fins_cdd_30j"].sum()) if "fins_cdd_30j" in df_arret.columns else 0.0
        mois_max_ar = int(df_arret["mois"].max()) if ("mois" in df_arret.columns and not df_arret.empty) else 12
        etp_ar = float(df_arret[df_arret["mois"] == mois_max_ar]["etp"].sum()) if "etp" in df_arret.columns else 0.0

        poids_etp = df_arret["etp"].clip(lower=0) if "etp" in df_arret.columns else pd.Series(dtype=float)
        if not poids_etp.empty and poids_etp.sum() > 0:
            abs_12m = float((df_arret["absenteisme_pct"] * poids_etp).sum() / poids_etp.sum())
        else:
            abs_12m = float(df_arret["absenteisme_pct"].mean()) if "absenteisme_pct" in df_arret.columns else 0.0

        budget_oeuvres_global_ke = (oeuv_eur_annuel * etp_ar) / 1000.0
        ecart_bud_ke = depense_12m - budget_12m
        ecart_bud_pct = ((ecart_bud_ke / budget_12m) * 100.0) if budget_12m > 0 else 0.0
        ecart_abs_rep = abs_12m - moy_abs_ref

        delta_abs_n1 = None
        delta_ms_n1 = None
        annee_prec = annee_arret - 1
        if not df_infra_all.empty and annee_prec in df_infra_all["annee"].values:
            df_n1 = df_infra_all[df_infra_all["annee"] == annee_prec]
            ms_n1 = float(df_n1["depense_012_ke"].sum()) if "depense_012_ke" in df_n1.columns else 0.0
            p_n1 = df_n1["etp"].clip(lower=0) if "etp" in df_n1.columns else pd.Series(dtype=float)
            abs_n1 = float((df_n1["absenteisme_pct"] * p_n1).sum() / p_n1.sum()) if (not p_n1.empty and p_n1.sum() > 0) else float(df_n1["absenteisme_pct"].mean())
            delta_abs_n1 = abs_12m - abs_n1
            delta_ms_n1 = ((depense_12m - ms_n1) / ms_n1 * 100.0) if ms_n1 > 0 else None
        elif not df_hist.empty and annee_prec in df_hist["annee"].values:
            row_n1 = df_hist[df_hist["annee"] == annee_prec].iloc[0]
            ms_n1 = float(row_n1.get("chapitre_012_ke", 0.0) or 0.0)
            abs_n1 = float(row_n1.get("absenteisme_pct", 0.0) or 0.0)
            delta_abs_n1 = abs_12m - abs_n1
            delta_ms_n1 = ((depense_12m - ms_n1) / ms_n1 * 100.0) if ms_n1 > 0 else None

        st.subheader(f"1. État figé sur {nb_mois_couverts} mois — Exercice {annee_arret} ({cadre_audit})")
        badge_ms, _, _, _ = evaluer_feu("derapage_012", ecart_bud_pct, df_ref)
        badge_abs, _, _, _ = evaluer_feu("absenteisme", abs_12m, df_ref)
        badge_stable, _, ecart_stab, _ = evaluer_feu("emploi_stable", part_emploi_stable, df_ref)
        badge_egal, _, ecart_egal, _ = evaluer_feu("egalite_fh", score_egalite_fh, df_ref)
        badge_oeuv, _, ecart_oeuv, _ = evaluer_feu("oeuvres_soc", oeuv_eur_annuel, df_ref)
        badge_form, _, ecart_form, _ = evaluer_feu("formation_pct", form_socle, df_ref)
        badge_rse, _, ecart_rse, _ = evaluer_feu("score_rse", rse_socle, df_ref)

        r1c1, r1c2, r1c3, r1c4 = st.columns(4)
        delta_ms_txt = f" • vs {annee_prec} : <b>{delta_ms_n1:+.1f}%</b>" if delta_ms_n1 is not None else ""
        with r1c1:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">{lbl_ms} ({annee_arret})</div>
                    <div class="kpi-value">{fmt_fr(depense_12m)} k€</div>
                    <div class="kpi-sub">Écart vs voté : <b>{ecart_bud_pct:+.2f}%</b> ({fmt_fr(ecart_bud_ke, 1)} k€){delta_ms_txt} • {etp_ar:.1f} ETP<br>{badge_ms}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        delta_abs_txt = f" • vs {annee_prec} : <b>{delta_abs_n1:+.2f} pt</b>" if delta_abs_n1 is not None else ""
        with r1c2:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Absentéisme moyen ({annee_arret})</div>
                    <div class="kpi-value">{abs_12m:.2f} %</div>
                    <div class="kpi-sub">Repère : <b>{moy_abs_ref:.1f} %</b> (Écart : <b>{ecart_abs_rep:+.2f} pt</b>){delta_abs_txt}<br>{badge_abs}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with r1c3:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">{lbl_emploi_stable}</div>
                    <div class="kpi-value">{part_emploi_stable:.0f} %</div>
                    <div class="kpi-sub">Repère : <b>{moy_emploi_stable_ref:.0f} %</b> (Écart : <b>{ecart_stab:+.0f} pt</b>) • {int(cdd_12m)} fins CDD<br>{badge_stable}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with r1c4:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Accidents du travail / service</div>
                    <div class="kpi-value">{int(nb_at_annuel)} AT</div>
                    <div class="kpi-sub">Heures sup. 12m : <b>{fmt_fr(hsup_12m)} h</b> • Vacants &gt;90j : <b>{int(vacants_12m)}</b><br><span class="badge-orange">🟠 Suivi sécurité</span></div>
                </div>""",
                unsafe_allow_html=True,
            )

        r2c1, r2c2, r2c3, r2c4 = st.columns(4)
        with r2c1:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Égalité Femmes / Hommes</div>
                    <div class="kpi-value">{score_egalite_fh:.0f} / 100</div>
                    <div class="kpi-sub">Repère : <b>{moy_egalite_ref:.0f} / 100</b> (Écart : <b>{ecart_egal:+.0f} pts</b>)<br>{badge_egal}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with r2c2:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Budget œuvres sociales</div>
                    <div class="kpi-value">{fmt_fr(budget_oeuvres_global_ke, 1)} k€</div>
                    <div class="kpi-sub">Soit <b>{oeuv_eur_annuel:.0f} €/pers.</b> (Repère : <b>{moy_oeuvres_ref:.0f} €</b>, {ecart_oeuv:+.0f} €)<br>{badge_oeuv}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with r2c3:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Effort de formation</div>
                    <div class="kpi-value">{form_socle:.2f} % MS</div>
                    <div class="kpi-sub">Repère : <b>{moy_form_ref:.2f} %</b> (Écart : <b>{ecart_form:+.2f} pt</b>)<br>{badge_form}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with r2c4:
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Score RSE &amp; Marque employeur</div>
                    <div class="kpi-value">{rse_socle:.0f} / 100</div>
                    <div class="kpi-sub">Repère RSE : <b>{valeur_repere(df_ref, 'score_rse', 56.0):.0f}/100</b> ({ecart_rse:+.0f} pts) • Marque : <b>{emp_socle:.0f}/100</b><br>{badge_rse}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        st.subheader("2. Déroulé mensuel & Répartition par périmètre")
        col_a1, col_a2 = st.columns(2)

        df_m12 = (
            df_arret.groupby("mois", as_index=False)
            .agg(
                budget_m=("budget_vote_ke", "sum"),
                depense_m=("depense_012_ke", "sum"),
                abs_m=("absenteisme_pct", "mean"),
                hsup_m=("heures_sup", "sum"),
            )
            .sort_values("mois")
        )

        df_f12 = (
            df_arret.groupby("filiere", as_index=False)
            .agg(
                etp_fin=("etp", "last"),
                budget_f=("budget_vote_ke", "sum"),
                depense_f=("depense_012_ke", "sum"),
                abs_f=("absenteisme_pct", "mean"),
                hsup_f=("heures_sup", "sum"),
            )
            .sort_values("abs_f", ascending=False)
        )
        df_f12["ecart_pct"] = np.where(
            df_f12["budget_f"] > 0,
            ((df_f12["depense_f"] - df_f12["budget_f"]) / df_f12["budget_f"]) * 100.0,
            0.0,
        )

        with col_a1:
            fig_m12 = go.Figure()
            fig_m12.add_trace(
                go.Bar(
                    x=df_m12["mois"],
                    y=df_m12["depense_m"],
                    name="Dépense mensuelle (k€)",
                    marker_color="#1d4ed8",
                )
            )
            fig_m12.add_trace(
                go.Scatter(
                    x=df_m12["mois"],
                    y=df_m12["budget_m"],
                    name="Budget voté / mois (k€)",
                    mode="lines+markers",
                    line=dict(color="#f59e0b", width=2.5, dash="dash"),
                )
            )
            fig_m12.update_layout(
                title=dict(text=f"Exécution mensuelle {annee_arret} (k€)", y=0.97, x=0.0, xanchor="left"),
                xaxis_title="Mois (1 à 12)",
                yaxis_title="k€",
                height=370,
                legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0),
                margin=dict(l=20, r=20, t=50, b=85),
            )
            st.plotly_chart(fig_m12, use_container_width=True)

        with col_a2:
            colors_f = [
                "#dc2626" if x > (moy_abs_ref + 0.8) else ("#f59e0b" if x > (moy_abs_ref - 0.5) else "#10b981")
                for x in df_f12["abs_f"]
            ]
            fig_f12 = go.Figure(
                go.Bar(
                    x=df_f12["abs_f"],
                    y=df_f12["filiere"],
                    orientation="h",
                    marker_color=colors_f,
                    text=[f"{v:.1f}% ({e:+.1f}%)" for v, e in zip(df_f12["abs_f"], df_f12["ecart_pct"])],
                    textposition="auto",
                )
            )
            fig_f12.add_vline(x=moy_abs_ref, line_dash="dot", line_color="#1e293b")
            fig_f12.update_layout(
                title=dict(text=f"Absentéisme par {lbl_perimetre.lower()} vs repère ({moy_abs_ref:.1f} %)", y=0.97, x=0.0, xanchor="left"),
                xaxis_title="%",
                height=370,
                margin=dict(l=20, r=20, t=50, b=60),
            )
            st.plotly_chart(fig_f12, use_container_width=True)

        st.subheader("3. Tableau annuel détaillé par périmètre")
        df_tab_arret = pd.DataFrame(
            {
                lbl_perimetre: df_f12["filiere"],
                "Effectif": df_f12["etp_fin"].apply(lambda x: f"{x:.1f} ETP"),
                "Budget 12m": df_f12["budget_f"].apply(lambda x: f"{fmt_fr(x, 1)} k€"),
                "Réalisé 12m": df_f12["depense_f"].apply(lambda x: f"{fmt_fr(x, 1)} k€"),
                "Écart budget": df_f12["ecart_pct"].apply(lambda x: f"{x:+.2f} %"),
                "Absentéisme moy.": df_f12["abs_f"].apply(lambda x: f"{x:.2f} %"),
                "Écart repère abs.": (df_f12["abs_f"] - moy_abs_ref).apply(lambda x: f"{x:+.2f} pt"),
                "Heures sup. 12m": df_f12["hsup_f"].apply(lambda x: f"{fmt_fr(x)} h"),
            }
        )
        st.dataframe(df_tab_arret, use_container_width=True, hide_index=True)

        st.subheader(f"4. Compte-rendu annuel ({annee_arret}) & Observations d'audit")
        observations_audit = st.text_area(
            "Observations d'audit / points à acter en séance (points forts, réserves, diligences)",
            value="",
            height=90,
            placeholder="Ex. : Vigilance sur les heures supplémentaires et l'absentéisme en périmètre médico-social ; vérifier le plan de prévention AT et l'évolution des postes vacants.",
        )

        pire_f_arret = df_f12.iloc[0] if not df_f12.empty else None
        texte_pire_arret = (
            f"Le périmètre le plus exposé sur l'exercice {annee_arret} est **{pire_f_arret['filiere']}** "
            f"(absentéisme moyen **{pire_f_arret['abs_f']:.2f} %**, écart budgétaire **{pire_f_arret['ecart_pct']:+.2f} %**, "
            f"**{fmt_fr(pire_f_arret['hsup_f'])} h** supplémentaires)."
            if pire_f_arret is not None
            else ""
        )
        texte_n1_arret = ""
        if delta_abs_n1 is not None or delta_ms_n1 is not None:
            parts_n1 = []
            if delta_ms_n1 is not None:
                parts_n1.append(f"évolution de masse salariale de **{delta_ms_n1:+.2f} %** vs {annee_prec}")
            if delta_abs_n1 is not None:
                parts_n1.append(f"évolution d'absentéisme de **{delta_abs_n1:+.2f} point(s)** vs {annee_prec}")
            texte_n1_arret = f" Comparaison interannuelle ({annee_arret} vs {annee_prec}) : " + " et ".join(parts_n1) + "."

        st.markdown(f"- **Cadre et soutenabilité budgétaire ({annee_arret}) :** dans le cadre « {cadre_audit} » (repère : {libelle_ref} • {anciennete_sel}), sur {nb_mois_couverts} mois consolidés, la masse salariale s'élève à **{fmt_fr(depense_12m)} k€** pour **{fmt_fr(budget_12m)} k€** votés (écart : **{ecart_bud_pct:+.2f} %**, soit **{fmt_fr(ecart_bud_ke, 1)} k€**), pour **{etp_ar:.1f} ETP** en fin de période.{texte_n1_arret}")
        st.markdown(f"- **Santé au travail, sécurité et stabilité de l'emploi ({annee_arret}) :** absentéisme moyen pondéré de **{abs_12m:.2f} %** (écart : **{ecart_abs_rep:+.2f} pt** vs repère {moy_abs_ref:.1f} %), **{int(nb_at_annuel)} accident(s) du travail / de service**, **{lbl_emploi_stable.lower()} à {part_emploi_stable:.0f} %** (repère : {moy_emploi_stable_ref:.0f} %), **{fmt_fr(hsup_12m)} h supplémentaires** cumulées. {texte_pire_arret}")
        st.markdown(f"- **Égalité F/H, œuvres sociales et formation ({annee_arret}) :** égalité Femmes / Hommes à **{score_egalite_fh:.0f}/100** (repère : {moy_egalite_ref:.0f}/100), budget œuvres sociales / action sociale estimé à **{fmt_fr(budget_oeuvres_global_ke, 1)} k€** (**{oeuv_eur_annuel:.0f} €/pers.** vs repère {moy_oeuvres_ref:.0f} €), effort de formation à **{form_socle:.2f} % MS** (repère : {moy_form_ref:.2f} %).")
        if observations_audit.strip():
            st.markdown(f"- **Observations d'audit / diligences :** {observations_audit.strip()}")

        rows_arret_html = []
        for _, r in df_tab_arret.iterrows():
            rows_arret_html.append("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in r.values) + "</tr>")
        th_arret_html = "".join(f"<th>{html.escape(str(c))}</th>" for c in df_tab_arret.columns)
        obs_html = f"<h2>3. Observations d'audit &amp; diligences</h2><p>{html.escape(observations_audit.strip())}</p>" if observations_audit.strip() else ""

        html_arret_complet = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>ARCHETYPE RH — Arrêt sur image annuel {annee_arret} — {html.escape(st.session_state['org_active'])}</title>
<style>
  body {{ font-family: Arial, sans-serif; color: #111827; margin: 28px; line-height: 1.5; }}
  .brand {{ font-size: 11px; font-weight: bold; letter-spacing: 0.08em; color: #1e3a5f; text-transform: uppercase; margin-bottom: 4px; }}
  h1 {{ font-size: 20px; margin-bottom: 4px; color: #0f172a; }}
  .meta {{ font-size: 13px; color: #475569; margin-bottom: 18px; }}
  h2 {{ font-size: 15px; margin-top: 22px; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; color: #1e293b; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: bold; }}
  .print-btn {{ background: #1e3a5f; color: #fff; border: none; padding: 9px 14px; border-radius: 6px; cursor: pointer; font-size: 13px; margin-bottom: 16px; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 12px; }} }}
</style>
</head>
<body>
  <div class="no-print">
    <button class="print-btn" onclick="window.print()">🖨️ Imprimer / Enregistrer en PDF</button>
  </div>
  <div class="brand">ARCHETYPE RH</div>
  <h1>Arrêt sur image annuel ({annee_arret}) — Consultations &amp; Audit</h1>
  <div class="meta">
    Structure : <strong>{html.escape(st.session_state['org_active'])}</strong> | Cadre : <strong>{html.escape(cadre_audit)}</strong> | Repère : <strong>{html.escape(libelle_ref)}</strong> | Mois : <strong>{nb_mois_couverts}/12</strong>
  </div>
  <h2>1. Chiffres clés de l'exercice {annee_arret}</h2>
  <ul>
    <li><strong>Masse salariale :</strong> {fmt_fr(depense_12m)} k€ vs {fmt_fr(budget_12m)} k€ votés ({ecart_bud_pct:+.2f} %, soit {fmt_fr(ecart_bud_ke, 1)} k€) • Effectif fin de période : {etp_ar:.1f} ETP.</li>
    <li><strong>Absentéisme, AT &amp; emploi stable :</strong> absentéisme moyen {abs_12m:.2f} % (repère {moy_abs_ref:.1f} %, écart {ecart_abs_rep:+.2f} pt) • {int(nb_at_annuel)} AT • {html.escape(lbl_emploi_stable)} : {part_emploi_stable:.0f} % (repère {moy_emploi_stable_ref:.0f} %) • {fmt_fr(hsup_12m)} h sup.</li>
    <li><strong>Égalité F/H, œuvres sociales &amp; formation :</strong> égalité F/H {score_egalite_fh:.0f}/100 (repère {moy_egalite_ref:.0f}/100) • budget œuvres sociales {fmt_fr(budget_oeuvres_global_ke, 1)} k€ ({oeuv_eur_annuel:.0f} €/pers., repère {moy_oeuvres_ref:.0f} €) • formation {form_socle:.2f} % MS (repère {moy_form_ref:.2f} %).</li>
  </ul>
  <h2>2. Détail par périmètre ({annee_arret})</h2>
  <table><thead><tr>{th_arret_html}</tr></thead><tbody>{''.join(rows_arret_html)}</tbody></table>
  {obs_html}
</body>
</html>"""

        md_lines = [
            f"# ARCHETYPE RH — Arrêt sur image annuel ({annee_arret}) — {st.session_state['org_active']}",
            f"- Cadre : {cadre_audit}",
            f"- Repère : {libelle_ref}",
            f"- Mois consolidés : {nb_mois_couverts}/12",
            f"- Masse salariale : {fmt_fr(depense_12m)} k€ ({ecart_bud_pct:+.2f} % vs voté) • Absentéisme moyen : {abs_12m:.2f} % (repère : {moy_abs_ref:.1f} %) • AT : {int(nb_at_annuel)} • {lbl_emploi_stable} : {part_emploi_stable:.0f} % • Égalité F/H : {score_egalite_fh:.0f}/100 • Budget œuvres sociales : {fmt_fr(budget_oeuvres_global_ke, 1)} k€ ({oeuv_eur_annuel:.0f} €/pers.) • Formation : {form_socle:.2f} % MS • Heures sup. : {fmt_fr(hsup_12m)} h",
            "",
            "## Détail par périmètre",
            *[f"- {r.iloc[0]} : effectif {r.iloc[1]}, budget {r.iloc[2]}, réalisé {r.iloc[3]} ({r.iloc[4]}), absentéisme {r.iloc[5]} ({r.iloc[6]}), heures sup. {r.iloc[7]}" for _, r in df_tab_arret.iterrows()],
        ]
        if observations_audit.strip():
            md_lines.extend(["", "## Observations d'audit", f"- {observations_audit.strip()}"])
        md_arret = "\n".join(md_lines)

        ca1, ca2, ca3 = st.columns(3)
        with ca1:
            st.download_button(
                f"⬇️ Bilan annuel {annee_arret} imprimable / PDF (.html)",
                data=html_arret_complet.encode("utf-8"),
                file_name=f"archetype_rh_arret_sur_image_{st.session_state['org_active']}_{annee_arret}.html",
                mime="text/html",
            )
        with ca2:
            st.download_button(
                f"⬇️ Compte-rendu annuel {annee_arret} (.md)",
                data=md_arret.encode("utf-8"),
                file_name=f"archetype_rh_arret_sur_image_{st.session_state['org_active']}_{annee_arret}.md",
                mime="text/markdown",
            )
        with ca3:
            st.download_button(
                f"⬇️ Tableau annuel {annee_arret} (.csv)",
                data=df_tab_arret.to_csv(index=False, sep=";").encode("utf-8-sig"),
                file_name=f"archetype_rh_arret_sur_image_{st.session_state['org_active']}_{annee_arret}.csv",
                mime="text/csv",
            )

    elif not df_hist.empty:
        st.info("Aucune donnée mensuelle (12 mois) n'est chargée pour cette structure : voici la synthèse issue de l'historique annuel enregistré.")
        st.dataframe(df_hist.sort_values("annee", ascending=False), use_container_width=True, hide_index=True)
    else:
        st.info("Aucune donnée mensuelle ni historique n'est encore chargée pour cette structure. Utilisez la vue **📥 Importer mes fichiers** pour importer vos données annuelles ou mensuelles.")


# ==============================================================================
# 5. VUES 1 & 2 : GOUVERNANCE STRATÉGIQUE & PILOTAGE OPÉRATIONNEL
# ==============================================================================
else:
    with st.sidebar:
        st.divider()
        st.markdown(f"### 🎛️ Simulateur (+5 ans dès {annee_courante + 1})")
        preset = st.selectbox(
            "Pré-configuration rapide",
            ["Personnalisé / Arbitrage libre", "Investissement Social & Attractivité", "Rigueur Budgétaire Stricte"],
        )

        if preset == "Investissement Social & Attractivité":
            def_pol, def_rempl, def_oeuvres, def_form, def_rse = 1.2, 100, 920, 1.55, 85
        elif preset == "Rigueur Budgétaire Stricte":
            def_pol, def_rempl, def_oeuvres, def_form, def_rse = 0.0, 86, 550, 0.70, 15
        else:
            def_pol, def_rempl, def_oeuvres, def_form, def_rse = 0.6, 98, 780, 1.30, 55

        socle_pct = st.slider(lbl_socle, 0.5, 3.0, 1.35, 0.05)
        pol_sal_pct = st.slider(lbl_pol_sal, -0.5, 2.5, def_pol, 0.1)
        rempl_pct = st.slider("Remplacement des départs (%)", 75, 110, def_rempl, 1)
        oeuvres_cible = st.slider(lbl_avantages, 450, 1200, def_oeuvres, 10)
        form_cible = st.slider("Plan de formation cible (% Masse Sal.)", 0.50, 2.20, def_form, 0.05)
        budget_rse_ke = st.slider("Budget annuel Prévention QVCT & RSE (k€/an)", 0, 150, def_rse, 5)

        with st.expander("⚙️ Hypothèses du modèle (DRH)"):
            st.caption("Ajustez ces paramètres selon les spécificités métier de la structure.")
            coeff_couts_caches = st.slider("Coeff. coûts cachés / pt absentéisme (part MS)", 0.0050, 0.0250, 0.0135, 0.0005, format="%.4f")
            poids_qvct = st.slider("Poids Prévention QVCT & RSE", 0.0, 0.80, 0.32, 0.02)
            poids_formation = st.slider("Poids Formation", 0.0, 0.80, 0.28, 0.02)
            poids_social = st.slider("Poids Œuvres sociales / action sociale", 0.0, 0.80, 0.25, 0.02)
            poids_non_rempl = st.slider("Poids surcharge non-remplacement", 0.0, 0.15, 0.045, 0.005, format="%.3f")

    etat_courant = consolider_etat_courant(con, annee_courante, df_hist)
    df_fil_eau, df_arbitre = projeter_5_ans(
        etat_courant,
        socle_pct,
        pol_sal_pct,
        rempl_pct,
        oeuvres_cible,
        form_cible,
        budget_rse_ke,
        poids_qvct=poids_qvct,
        poids_formation=poids_formation,
        poids_social=poids_social,
        poids_non_rempl=poids_non_rempl,
        coeff_couts_caches=coeff_couts_caches,
    )

    cols_communes = ["annee", "statut", "etp", "chapitre_012_ke", "absenteisme_pct", "oeuvres_soc_eur", "formation_pct", "delai_recrut_j", "turnover_pct", "score_rse", "score_marque_emp"]
    etat_row = pd.DataFrame([{k: etat_courant.get(k, 0) for k in cols_communes}])

    if not df_hist.empty:
        df_h_clean = df_hist[[c for c in cols_communes if c in df_hist.columns]].sort_values("annee")
        df_h_sans_courante = df_h_clean[df_h_clean["annee"] != annee_courante]
        df_passe_present = pd.concat([df_h_sans_courante, etat_row], ignore_index=True).sort_values("annee")
    else:
        df_passe_present = etat_row

    df_par_filiere_diag = None
    if not df_infra_courante.empty:
        df_par_filiere_diag = con.execute(
            """
            SELECT filiere, ROUND(AVG(absenteisme_pct), 2) AS abs_moyen,
                   ROUND((SUM(depense_012_ke) - SUM(budget_vote_ke)) / NULLIF(SUM(budget_vote_ke), 0) * 100, 2) AS derive_pct
            FROM infra_courante GROUP BY filiere ORDER BY abs_moyen DESC
            """
        ).df()

    if "Gouvernance" in mode_vue:
        an_fin = annee_courante + 5
        afficher_entete_archetype_rh(
            f"Cockpit de Gouvernance Stratégique ({int(df_passe_present['annee'].min())} – {an_fin})",
            f"Structure : {st.session_state['org_active']} • Repère : {libelle_ref} • Exercice : {annee_courante}",
        )

        afficher_bloc_pedagogique_et_normes()

        st.subheader(f"1. État de santé à date ({annee_courante} confronté au repère : {libelle_ref})")
        c1, c2, c3, c4 = st.columns(4)

        with c1:
            badge, _, _, moy_d = evaluer_feu("derapage_012", etat_courant["derapage_012_pct"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">{lbl_ms} ({annee_courante})</div>
                    <div class="kpi-value">{fmt_fr(etat_courant['chapitre_012_ke'])} k€</div>
                    <div class="kpi-sub">Écart vs voté : <b>{etat_courant['derapage_012_pct']:+.2f}%</b> (Repère : {moy_d:+.1f}%) • {etat_courant['etp']} ETP<br>{badge}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with c2:
            badge, _, ecart_a, moy_a = evaluer_feu("absenteisme", etat_courant["absenteisme_pct"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Taux d'absentéisme {annee_courante}</div>
                    <div class="kpi-value">{etat_courant['absenteisme_pct']} %</div>
                    <div class="kpi-sub">Repère : <b>{moy_a:.1f} %</b> (Écart : <b>{ecart_a:+.1f} pt</b>)<br>{badge}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with c3:
            badge, _, ecart_m, moy_m = evaluer_feu("marque_emp", etat_courant["score_marque_emp"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Indice Marque Employeur</div>
                    <div class="kpi-value">{etat_courant['score_marque_emp']:.0f} / 100</div>
                    <div class="kpi-sub">Repère : <b>{moy_m:.0f}/100</b> ({ecart_m:+.0f} pts) • Délai : <b>{etat_courant['delai_recrut_j']:.0f} j</b> (Repère : {moy_delai_ref:.0f} j)<br>{badge}</div>
                </div>""",
                unsafe_allow_html=True,
            )

        with c4:
            badge, _, ecart_r, moy_r = evaluer_feu("score_rse", etat_courant["score_rse"], df_ref)
            st.markdown(
                f"""<div class="kpi-card">
                    <div class="kpi-title">Score RSE &amp; Transition</div>
                    <div class="kpi-value">{etat_courant['score_rse']:.0f} / 100</div>
                    <div class="kpi-sub">Repère : <b>{moy_r:.0f}/100</b> (Écart : <b>{ecart_r:+.0f} pts</b>)<br>{badge}</div>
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
                title=dict(text=f"{lbl_ms} (k€)", y=0.97, x=0.0, xanchor="left"),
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
            fig_abs.add_trace(go.Scatter(x=x_all, y=[moy_abs_ref] * len(x_all), mode="lines", name=f"Repère ({moy_abs_ref:.1f} %)", line=dict(color="#f59e0b", width=2, dash="dot")))
            fig_abs.add_vline(x=annee_courante, line_dash="dot", line_color="#dc2626")
            fig_abs.update_layout(
                title=dict(text=f"Taux d'Absentéisme (%) vs {libelle_ref}", y=0.97, x=0.0, xanchor="left"),
                xaxis_title=f"Exercice (ligne rouge = {annee_courante})",
                yaxis_title="%",
                height=420,
                legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0),
                margin=dict(l=20, r=20, t=55, b=95),
            )
            st.plotly_chart(fig_abs, use_container_width=True)

        st.subheader(f"3. Bilan d'arbitrage à horizon {an_fin}")
        cible_fin = df_arbitre.iloc[-1]
        cumul_eco = float(df_arbitre["economie_couts_caches_ke"].sum())
        ecart_ms = float(df_arbitre["chapitre_012_ke"].sum() - df_fil_eau["chapitre_012_ke"].sum())

        b1, b2, b3 = st.columns([1.2, 1.2, 1.6])
        with b1:
            st.metric("Écart cumulé Masse Sal. sur 5 ans", f"{fmt_fr(ecart_ms)} k€", f"{cible_fin['etp']} ETP en {an_fin}", delta_color="off")
            st.metric("Coûts cachés évités (cumul 5 ans)", f"{fmt_fr(cumul_eco)} k€")
        with b2:
            st.metric("Indice Marque Employeur (+5 ans)", f"{cible_fin['score_marque_emp']:.0f} / 100", f"{cible_fin['score_marque_emp'] - etat_courant['score_marque_emp']:+.0f} pts")
            st.metric("Indice RSE & Transition (+5 ans)", f"{cible_fin['score_rse']:.0f} / 100", f"{cible_fin['score_rse'] - etat_courant['score_rse']:+.0f} pts")
        with b3:
            st.info(
                f"Synthèse ({an_fin}) — Repère : {libelle_ref}. "
                f"Budget œuvres sociales/action sociale cible : {oeuvres_cible} €/pers. • Formation cible : {form_cible} %. "
                f"Coûts cachés évités cumulés (coeff. {coeff_couts_caches:.4f}) : {fmt_fr(cumul_eco)} k€ • Absentéisme projeté en {an_fin} : {cible_fin['absenteisme_pct']} %."
            )

        st.subheader("4. Compte-rendu détaillé pour instances & IRP")
        df_comp_irp = construire_tableau_comparatif_irp(etat_courant, df_ref, cible_fin, an_fin)
        diag_info = construire_textes_diagnostic(
            st.session_state["org_active"],
            libelle_ref,
            anciennete_sel,
            moy_abs_ref,
            annee_courante,
            etat_courant,
            df_passe_present,
            df_fil_eau,
            df_arbitre,
            oeuvres_cible,
            form_cible,
            budget_rse_ke,
            coeff_couts_caches,
            df_par_filiere_diag,
        )

        st.markdown("**Constats factuels à date**")
        st.markdown(f"- **Masse salariale / Charges de personnel :** {fmt_fr(etat_courant['chapitre_012_ke'])} k€ pour {etat_courant['etp']} ETP (écart vs budget voté : {etat_courant['derapage_012_pct']:+.2f} % sur {fmt_fr(etat_courant['budget_vote_ke'])} k€).")
        st.markdown(f"- **Santé au travail & absentéisme :** {diag_info['tendance_abs']}")
        st.markdown(f"- **Formation, œuvres sociales & RSE :** effort de formation {etat_courant['formation_pct']:.2f} %, budget œuvres sociales/action sociale {etat_courant['oeuvres_soc_eur']:.0f} €/pers., délai de recrutement {etat_courant['delai_recrut_j']:.0f} j, turnover {etat_courant['turnover_pct']:.1f} %, marque employeur {etat_courant['score_marque_emp']:.0f}/100, score RSE {etat_courant['score_rse']:.0f}/100.")
        if diag_info["texte_filiere"]:
            st.markdown(f"- **Point de vigilance opérationnel :** {diag_info['texte_filiere']}")

        st.markdown("**Tableau comparatif de référence et projection**")
        st.dataframe(df_comp_irp, use_container_width=True, hide_index=True)

        col_irp_g1, col_irp_g2 = st.columns(2)
        with col_irp_g1:
            cats_irp = ["Absentéisme (%)", "Effort formation (%)", "Turnover (%)"]
            vals_struct = [etat_courant["absenteisme_pct"], etat_courant["formation_pct"], etat_courant["turnover_pct"]]
            vals_rep = [
                valeur_repere(df_ref, "absenteisme", 9.8),
                valeur_repere(df_ref, "formation_pct", 1.25),
                valeur_repere(df_ref, "turnover", 9.5),
            ]
            fig_irp_ratios = go.Figure()
            fig_irp_ratios.add_trace(go.Bar(name=f"Structure ({annee_courante})", x=cats_irp, y=vals_struct, marker_color="#2563eb"))
            fig_irp_ratios.add_trace(go.Bar(name="Repère sélectionné", x=cats_irp, y=vals_rep, marker_color="#94a3b8"))
            fig_irp_ratios.update_layout(
                barmode="group",
                title=dict(text="Confrontation des ratios clés (%) au repère", y=0.97, x=0.0, xanchor="left"),
                yaxis_title="%",
                height=340,
                legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0),
                margin=dict(l=20, r=20, t=50, b=80),
            )
            st.plotly_chart(fig_irp_ratios, use_container_width=True)

        with col_irp_g2:
            fig_eco = go.Figure(
                go.Bar(
                    x=df_arbitre["annee"].astype(str),
                    y=df_arbitre["economie_couts_caches_ke"],
                    marker_color="#0f766e",
                    text=[f"{v:+.0f} k€" for v in df_arbitre["economie_couts_caches_ke"]],
                    textposition="auto",
                )
            )
            fig_eco.update_layout(
                title=dict(text="Coûts cachés d'absentéisme évités / an (k€, simulation)", y=0.97, x=0.0, xanchor="left"),
                xaxis_title="Exercice",
                yaxis_title="k€ / an",
                height=340,
                margin=dict(l=20, r=20, t=50, b=60),
            )
            st.plotly_chart(fig_eco, use_container_width=True)

        st.markdown("**Analyse croisée, ancienneté et points de discussion IRP**")
        st.markdown(f"- {diag_info['nuance_anc']}")
        st.markdown("- Les variations d'absentéisme, de délais de recrutement, de turnover et d'heures supplémentaires doivent être examinées conjointement : lorsqu'un poste reste vacant ou qu'un arrêt se prolonge, la charge reportée sur les équipes présentes alimente la tension organisationnelle.")
        st.markdown(f"- **Scénario arbitré ({an_fin}) :** écart cumulé de masse salariale de {fmt_fr(diag_info['ecart_ms_cum'])} k€ vs Fil de l'eau, {fmt_fr(diag_info['cumul_eco'])} k€ de coûts cachés évités (coeff. {coeff_couts_caches:.4f}, à calibrer sur les coûts réels de remplacement), absentéisme projeté {cible_fin['absenteisme_pct']:.2f} %.")
        st.markdown("- **Points à soumettre en instance (CST / CSE / Gouvernance) :** (1) priorités de prévention QVCT et d'organisation sur les périmètres sollicités ; (2) arbitrage pluriannuel entre investissement humain et maîtrise de la masse salariale nette ; (3) recalage éventuel des hypothèses à partir des données internes.")

        rapport_html = generer_rapport_html_imprimable(
            st.session_state["org_active"],
            libelle_ref,
            annee_courante,
            etat_courant,
            diag_info,
            oeuvres_cible,
            form_cible,
            budget_rse_ke,
            coeff_couts_caches,
            df_comp_irp,
        )
        rapport_md = generer_texte_md_propre(
            st.session_state["org_active"],
            libelle_ref,
            annee_courante,
            etat_courant,
            diag_info,
            oeuvres_cible,
            form_cible,
            budget_rse_ke,
            coeff_couts_caches,
            df_comp_irp,
        )

        col_dl1, col_dl2, col_dl3 = st.columns(3)
        with col_dl1:
            st.download_button(
                "⬇️ Rapport imprimable / PDF (.html)",
                data=rapport_html.encode("utf-8"),
                file_name=f"archetype_rh_rapport_irp_{st.session_state['org_active']}_{annee_courante}.html",
                mime="text/html",
            )
        with col_dl2:
            st.download_button(
                "⬇️ Compte-rendu texte (.md)",
                data=rapport_md.encode("utf-8"),
                file_name=f"archetype_rh_compte_rendu_irp_{st.session_state['org_active']}_{annee_courante}.md",
                mime="text/markdown",
            )
        with col_dl3:
            st.download_button(
                "⬇️ Tableau comparatif (.csv)",
                data=df_comp_irp.to_csv(index=False, sep=";").encode("utf-8-sig"),
                file_name=f"archetype_rh_tableau_comparatif_{st.session_state['org_active']}_{annee_courante}.csv",
                mime="text/csv",
            )

    else:
        afficher_entete_archetype_rh(
            f"Atelier de Pilotage Opérationnel — {annee_courante}",
            f"Structure : {st.session_state['org_active']} • Repère : {libelle_ref} (Absentéisme : {moy_abs_ref:.1f} % • Turnover : {moy_turnover_ref:.1f} %)",
        )
        afficher_bloc_pedagogique_et_normes()

        if df_infra_courante.empty:
            st.warning("Aucune donnée mensuelle chargée pour cette structure. Utilisez la vue 📥 Importer mes fichiers dans le menu de gauche.")
        else:
            liste_filieres = [f"Tous les périmètres ({lbl_perimetre.lower()}s)"] + sorted(df_infra_courante["filiere"].dropna().unique().tolist())
            filiere_sel = st.selectbox(f"Filtrer le périmètre ({lbl_perimetre.lower()}) :", liste_filieres)
            clause_where = "" if filiere_sel.startswith("Tous les périmètres") else f"WHERE filiere = '{filiere_sel.replace(chr(39), chr(39)*2)}'"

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
            k1.metric("Consommé Paie (à date)", f"{fmt_fr(real_11m)} k€", f"{(real_11m/max(bud_12m,1))*100:.1f} % du voté", delta_color="off")
            k2.metric("Atterrissage vs Voté", f"{fmt_fr(att_12m)} k€", f"{fmt_fr(att_12m - bud_12m, 1)} k€", delta_color="inverse")
            k3.metric("Postes vacants > 90 j", f"{int(nb_vacants)} postes", f"{int(nb_cdd)} fins CDD sous 30 j", delta_color="inverse" if nb_vacants > 4 else "off")
            k4.metric("Heures sup. (à date)", f"{fmt_fr(cumul_hsup)} h")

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
                fig_exec.update_layout(title=f"Exécution cumulée — {lbl_ms} (k€)", xaxis_title="Mois", height=350, margin=dict(l=20, r=20, t=50, b=20))
                st.plotly_chart(fig_exec, use_container_width=True)

            with col_op2:
                colors = ["#dc2626" if x > (moy_abs_ref + 0.8) else ("#f59e0b" if x > (moy_abs_ref - 0.5) else "#10b981") for x in df_par_filiere_diag["abs_moyen"]]
                fig_fil = go.Figure(
                    go.Bar(
                        x=df_par_filiere_diag["abs_moyen"],
                        y=df_par_filiere_diag["filiere"],
                        orientation="h",
                        marker_color=colors,
                        text=[f"{v}% ({d:+.1f}%)" for v, d in zip(df_par_filiere_diag["abs_moyen"], df_par_filiere_diag["derive_pct"])],
                        textposition="auto",
                    )
                )
                fig_fil.add_vline(x=moy_abs_ref, line_dash="dot", line_color="#1e293b")
                fig_fil.update_layout(title=f"Absentéisme vs {libelle_ref} ({moy_abs_ref:.1f} %)", height=350, margin=dict(l=20, r=20, t=50, b=20))
                st.plotly_chart(fig_fil, use_container_width=True)

            if df_par_filiere_diag is not None and not df_par_filiere_diag.empty:
                pire_f = df_par_filiere_diag.iloc[0]
                st.info(
                    f"Diagnostic opérationnel ({libelle_ref}) : le périmètre {pire_f['filiere']} présente un absentéisme moyen de "
                    f"{pire_f['abs_moyen']} % (repère : {moy_abs_ref:.1f} %) et un écart budgétaire de {pire_f['derive_pct']:+.1f} %."
                )

        st.subheader("📋 Registre des Plans d'Action Correctifs (avec volet financier)")
        liste_f_act = [
            "Accompagnement & Insertion",
            "Médico-social & Soins",
            "Animation & Médiation",
            "Support & Direction",
            "Technique / Opérations",
            "Transverse / Direction",
        ]
        col_tab, col_form = st.columns([1.9, 1.1])
        with col_form:
            with st.form("ajout_action_form", clear_on_submit=True):
                st.markdown("**➕ Nouvelle action & chiffrage**")
                f_cible = st.selectbox(f"{lbl_perimetre} concerné(e)", liste_f_act)
                ind_cible = st.selectbox(
                    "Indicateur ciblé",
                    ["Absentéisme / AT", "Attractivité recrutement", "Dépassement Heures Sup", "Formation obligatoire", "Mobilité RSE"],
                )
                libelle_act = st.text_input("Description de l'action")
                resp_act = st.text_input("Pilote", value="DRH / Direction")
                col_fin1, col_fin2 = st.columns(2)
                with col_fin1:
                    bud_act_ke = st.number_input("Budget estimé (k€)", min_value=0.0, max_value=2000.0, value=15.0, step=1.0)
                with col_fin2:
                    gain_act_ke = st.number_input("Gain / Coûts évités (k€)", min_value=0.0, max_value=2000.0, value=25.0, step=1.0)
                statut_act = st.selectbox("Statut", ["En cours", "À arbitrer", "Validé"])
                if st.form_submit_button("Enregistrer sur Supabase") and libelle_act.strip():
                    ajouter_plan_action(
                        f_cible,
                        ind_cible,
                        libelle_act.strip(),
                        resp_act,
                        statut_act,
                        st.session_state["org_active"],
                        budget_estime_ke=bud_act_ke,
                        gain_estime_ke=gain_act_ke,
                    )
                    st.cache_data.clear()
                    st.success("Action sauvegardée.")
                    st.rerun()

        with col_tab:
            df_act = lister_plans_action(st.session_state["org_active"])
            if df_act.empty:
                st.info("Aucune action enregistrée pour cette structure.")
            else:
                tot_bud = float(df_act["budget_estime_ke"].sum())
                tot_gain = float(df_act["gain_estime_ke"].sum())
                tot_net = tot_gain - tot_bud
                m1, m2, m3 = st.columns(3)
                m1.metric("Budget actions cumulé", f"{fmt_fr(tot_bud, 1)} k€")
                m2.metric("Gains / Coûts évités", f"{fmt_fr(tot_gain, 1)} k€")
                m3.metric("Solde net estimé", f"{fmt_fr(tot_net, 1)} k€")

                df_aff = pd.DataFrame(
                    {
                        "Périmètre": df_act["filiere"],
                        "Indicateur": df_act["indicateur_cible"],
                        "Action": df_act["action_libelle"],
                        "Pilote": df_act["responsable"],
                        "Budget": df_act["budget_estime_ke"].apply(lambda x: f"{fmt_fr(x, 1)} k€"),
                        "Gain est.": df_act["gain_estime_ke"].apply(lambda x: f"{fmt_fr(x, 1)} k€"),
                        "Solde net": (df_act["gain_estime_ke"] - df_act["budget_estime_ke"]).apply(lambda x: f"{x:+.1f} k€"),
                        "Statut": df_act["statut"],
                    }
                )
                st.dataframe(
                    df_aff,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Action": st.column_config.TextColumn("Action", width="large"),
                        "Statut": st.column_config.TextColumn("Statut", width="small"),
                    },
                )
