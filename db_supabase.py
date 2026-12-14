import io
import re
import unicodedata
import numpy as np
import pandas as pd
import streamlit as st
from supabase import Client, create_client

try:
    from docx import Document
except ImportError:
    Document = None

COLONNES_HIST = [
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

COLONNES_INFRA = [
    "annee",
    "mois",
    "statut_mois",
    "filiere",
    "etp",
    "budget_vote_ke",
    "depense_012_ke",
    "absenteisme_pct",
    "postes_vacants_90j",
    "fins_cdd_30j",
    "heures_sup",
]

TYPES_STRUCTURE = [
    "Collectivité territoriale",
    "Structure ESS",
    "Entreprise privée",
]

TAILLES_COLLECTIVITE = [
    "Petite collectivité (< 50 agents)",
    "Collectivité intermédiaire (50 à 349 agents)",
    "Grande collectivité / EPCI (350 agents et +)",
]

SECTEURS_ESS = [
    "Autres (Moyenne ESS)",
    "Action sociale, Médico-social & Handicap (ESMS)",
    "Santé & Soins",
    "Éducation, Formation & Éducation populaire",
    "Sport, Culture, Loisirs & Tourisme social",
    "Insertion, Économie circulaire & Transition écologique",
    "Banque, Assurance, Mutuelles & Coopératives",
]

TAILLES_ESS = [
    "Petite structure ESS (< 50 salariés)",
    "Structure ESS intermédiaire (50 à 249 salariés)",
    "Grande structure ESS (250 salariés et +)",
]

SECTEURS_PRIVE = [
    "Autres (Moyenne Entreprises)",
    "Industrie",
    "Services & Conseil",
    "Commerce & Distribution",
    "BTP & Construction",
    "Santé, Hôtellerie & Services aux personnes",
]

TAILLES_PRIVE = [
    "TPE / PME (< 50 salariés)",
    "ETI / Espace intermédiaire (50 à 249 salariés)",
    "Grande entreprise (250 salariés et +)",
]

TRANCHES_ANCIENNETE = [
    "Structure établie (5 à 15 ans)",
    "Jeune structure (< 5 ans)",
    "Structure mature / ancienne (15 ans et +)",
]


def _contexte_utilisateur(
    user_email: str | None = None, est_admin: bool | None = None
) -> tuple[str | None, bool]:
    """Récupère automatiquement l'email et le statut admin de la session en cours."""
    email = user_email
    if not email and "auth_user" in st.session_state:
        auth_u = st.session_state["auth_user"]
        email = getattr(auth_u, "email", None)
    email_norm = email.strip().lower() if email else None

    if est_admin is not None:
        admin_flag = bool(est_admin)
    else:
        admin_flag = bool(st.session_state.get("auth_est_admin", False))

    return email_norm, admin_flag


def obtenir_referentiel_benchmark(
    type_structure: str,
    taille_coll: str = "Collectivité intermédiaire (50 à 349 agents)",
    secteur_ess: str = "Autres (Moyenne ESS)",
    taille_ess: str = "Structure ESS intermédiaire (50 à 249 salariés)",
    secteur_prive: str = "Autres (Moyenne Entreprises)",
    taille_prive: str = "ETI / Espace intermédiaire (50 à 249 salariés)",
    anciennete: str = "Structure établie (5 à 15 ans)",
) -> tuple[pd.DataFrame, str]:
    delta_anc_abs = {
        "Jeune structure (< 5 ans)": -0.3,
        "Structure établie (5 à 15 ans)": 0.0,
        "Structure mature / ancienne (15 ans et +)": +0.4,
    }.get(anciennete, 0.0)

    delta_anc_rse = {
        "Jeune structure (< 5 ans)": -5.0,
        "Structure établie (5 à 15 ans)": 0.0,
        "Structure mature / ancienne (15 ans et +)": +4.0,
    }.get(anciennete, 0.0)

    delta_anc_turnover = {
        "Jeune structure (< 5 ans)": +1.5,
        "Structure établie (5 à 15 ans)": 0.0,
        "Structure mature / ancienne (15 ans et +)": -0.8,
    }.get(anciennete, 0.0)

    if type_structure == "Collectivité territoriale":
        ajust_taille_abs = {
            "Petite collectivité (< 50 agents)": -0.7,
            "Collectivité intermédiaire (50 à 349 agents)": 0.0,
            "Grande collectivité / EPCI (350 agents et +)": +0.6,
        }.get(taille_coll, 0.0)

        ajust_taille_delai = {
            "Petite collectivité (< 50 agents)": -8.0,
            "Collectivité intermédiaire (50 à 349 agents)": 0.0,
            "Grande collectivité / EPCI (350 agents et +)": +10.0,
        }.get(taille_coll, 0.0)

        ajust_taille_rse = {
            "Petite collectivité (< 50 agents)": -5.0,
            "Collectivité intermédiaire (50 à 349 agents)": 0.0,
            "Grande collectivité / EPCI (350 agents et +)": +7.0,
        }.get(taille_coll, 0.0)

        moy_abs = round(9.8 + ajust_taille_abs + delta_anc_abs, 1)
        moy_delai = round(84.0 + ajust_taille_delai, 0)
        moy_oeuvres = 690.0
        moy_form = 1.25
        moy_rse = round(float(np.clip(56.0 + ajust_taille_rse + delta_anc_rse, 25, 90)), 0)
        moy_marque = 62.0
        moy_turnover = round(max(3.0, 8.2 + delta_anc_turnover), 1)
        moy_egalite = 76.0
        moy_emploi_stable = 84.0
        moy_derap = 0.5
        libelle_ref = f"Collectivité — {taille_coll} • {anciennete}"

    elif type_structure == "Structure ESS":
        base_ess = {
            "Autres (Moyenne ESS)": {"abs": 9.1, "delai": 76.0, "oeuvres": 635.0, "form": 1.30, "rse": 58.0, "marque": 60.0, "turn": 9.5, "egal": 78.0, "stable": 83.0},
            "Action sociale, Médico-social & Handicap (ESMS)": {"abs": 11.4, "delai": 92.0, "oeuvres": 620.0, "form": 1.35, "rse": 54.0, "marque": 55.0, "turn": 12.2, "egal": 79.0, "stable": 85.0},
            "Santé & Soins": {"abs": 10.6, "delai": 88.0, "oeuvres": 660.0, "form": 1.40, "rse": 57.0, "marque": 57.0, "turn": 11.0, "egal": 77.0, "stable": 84.0},
            "Éducation, Formation & Éducation populaire": {"abs": 7.8, "delai": 66.0, "oeuvres": 580.0, "form": 1.45, "rse": 60.0, "marque": 62.0, "turn": 8.8, "egal": 80.0, "stable": 80.0},
            "Sport, Culture, Loisirs & Tourisme social": {"abs": 8.2, "delai": 64.0, "oeuvres": 520.0, "form": 1.15, "rse": 59.0, "marque": 61.0, "turn": 11.5, "egal": 76.0, "stable": 75.0},
            "Insertion, Économie circulaire & Transition écologique": {"abs": 8.9, "delai": 70.0, "oeuvres": 560.0, "form": 1.35, "rse": 67.0, "marque": 60.0, "turn": 13.0, "egal": 75.0, "stable": 72.0},
            "Banque, Assurance, Mutuelles & Coopératives": {"abs": 7.2, "delai": 58.0, "oeuvres": 820.0, "form": 1.55, "rse": 65.0, "marque": 68.0, "turn": 7.4, "egal": 81.0, "stable": 91.0},
        }.get(
            secteur_ess,
            {"abs": 9.1, "delai": 76.0, "oeuvres": 635.0, "form": 1.30, "rse": 58.0, "marque": 60.0, "turn": 9.5, "egal": 78.0, "stable": 83.0},
        )

        delta_taille_abs = {
            "Petite structure ESS (< 50 salariés)": -0.6,
            "Structure ESS intermédiaire (50 à 249 salariés)": 0.0,
            "Grande structure ESS (250 salariés et +)": +0.7,
        }.get(taille_ess, 0.0)

        delta_taille_rse = {
            "Petite structure ESS (< 50 salariés)": -4.0,
            "Structure ESS intermédiaire (50 à 249 salariés)": 0.0,
            "Grande structure ESS (250 salariés et +)": +6.0,
        }.get(taille_ess, 0.0)

        moy_abs = round(base_ess["abs"] + delta_taille_abs + delta_anc_abs, 1)
        moy_delai = round(base_ess["delai"], 0)
        moy_oeuvres = round(base_ess["oeuvres"], 0)
        moy_form = round(base_ess["form"], 2)
        moy_rse = round(float(np.clip(base_ess["rse"] + delta_taille_rse + delta_anc_rse, 25, 92)), 0)
        moy_marque = round(base_ess["marque"], 0)
        moy_turnover = round(max(3.0, base_ess["turn"] + delta_anc_turnover), 1)
        moy_egalite = round(base_ess["egal"], 0)
        moy_emploi_stable = round(base_ess["stable"], 0)
        moy_derap = 0.6
        libelle_ref = f"ESS — {secteur_ess} • {taille_ess} • {anciennete}"

    else:
        base_prive = {
            "Autres (Moyenne Entreprises)": {"abs": 6.8, "delai": 54.0, "oeuvres": 740.0, "form": 1.50, "rse": 56.0, "marque": 64.0, "turn": 10.5, "egal": 77.0, "stable": 86.0},
            "Industrie": {"abs": 7.4, "delai": 62.0, "oeuvres": 790.0, "form": 1.55, "rse": 58.0, "marque": 62.0, "turn": 8.9, "egal": 73.0, "stable": 88.0},
            "Services & Conseil": {"abs": 5.2, "delai": 48.0, "oeuvres": 850.0, "form": 1.70, "rse": 60.0, "marque": 68.0, "turn": 13.5, "egal": 78.0, "stable": 89.0},
            "Commerce & Distribution": {"abs": 7.6, "delai": 45.0, "oeuvres": 650.0, "form": 1.25, "rse": 53.0, "marque": 59.0, "turn": 14.2, "egal": 76.0, "stable": 82.0},
            "BTP & Construction": {"abs": 7.9, "delai": 56.0, "oeuvres": 710.0, "form": 1.35, "rse": 54.0, "marque": 60.0, "turn": 11.8, "egal": 68.0, "stable": 85.0},
            "Santé, Hôtellerie & Services aux personnes": {"abs": 8.7, "delai": 58.0, "oeuvres": 590.0, "form": 1.20, "rse": 52.0, "marque": 56.0, "turn": 15.0, "egal": 77.0, "stable": 79.0},
        }.get(
            secteur_prive,
            {"abs": 6.8, "delai": 54.0, "oeuvres": 740.0, "form": 1.50, "rse": 56.0, "marque": 64.0, "turn": 10.5, "egal": 77.0, "stable": 86.0},
        )

        delta_taille_abs_p = {
            "TPE / PME (< 50 salariés)": -0.5,
            "ETI / Espace intermédiaire (50 à 249 salariés)": 0.0,
            "Grande entreprise (250 salariés et +)": +0.6,
        }.get(taille_prive, 0.0)

        delta_taille_rse_p = {
            "TPE / PME (< 50 salariés)": -5.0,
            "ETI / Espace intermédiaire (50 à 249 salariés)": 0.0,
            "Grande entreprise (250 salariés et +)": +8.0,
        }.get(taille_prive, 0.0)

        moy_abs = round(base_prive["abs"] + delta_taille_abs_p + delta_anc_abs, 1)
        moy_delai = round(base_prive["delai"], 0)
        moy_oeuvres = round(base_prive["oeuvres"], 0)
        moy_form = round(base_prive["form"], 2)
        moy_rse = round(float(np.clip(base_prive["rse"] + delta_taille_rse_p + delta_anc_rse, 25, 92)), 0)
        moy_marque = round(base_prive["marque"], 0)
        moy_turnover = round(max(3.0, base_prive["turn"] + delta_anc_turnover), 1)
        moy_egalite = round(base_prive["egal"], 0)
        moy_emploi_stable = round(base_prive["stable"], 0)
        moy_derap = 0.5
        libelle_ref = f"Entreprise — {secteur_prive} • {taille_prive} • {anciennete}"

    rows = [
        ("absenteisme", "Taux d'absentéisme global", "%", moy_abs, round(moy_abs - 0.5, 1), round(moy_abs + 0.8, 1), "lower_better"),
        ("delai_recrut", "Délai moyen de recrutement", "j", moy_delai, round(moy_delai - 8.0, 0), round(moy_delai + 12.0, 0), "lower_better"),
        ("turnover", "Taux de turnover annuel", "%", moy_turnover, round(moy_turnover - 1.0, 1), round(moy_turnover + 2.0, 1), "lower_better"),
        ("oeuvres_soc", "Budget œuvres sociales / action sociale / pers.", "€", moy_oeuvres, round(moy_oeuvres + 30.0, 0), round(moy_oeuvres - 90.0, 0), "higher_better"),
        ("formation_pct", "Effort de formation (hors cotis.)", "% MS", moy_form, round(moy_form + 0.05, 2), round(moy_form - 0.25, 2), "higher_better"),
        ("egalite_fh", "Égalité professionnelle Femmes / Hommes", "/100", moy_egalite, round(moy_egalite + 4.0, 0), round(moy_egalite - 8.0, 0), "higher_better"),
        ("emploi_stable", "Part des emplois stables (CDI / Titulaires)", "%", moy_emploi_stable, round(moy_emploi_stable + 3.0, 0), round(moy_emploi_stable - 7.0, 0), "higher_better"),
        ("score_rse", "Indice RSE & Transition", "/100", moy_rse, round(moy_rse + 4.0, 0), round(moy_rse - 8.0, 0), "higher_better"),
        ("marque_emp", "Indice Marque Employeur", "/100", moy_marque, round(moy_marque + 3.0, 0), round(moy_marque - 8.0, 0), "higher_better"),
        ("derapage_012", "Écart Atterrissage vs Budget", "%", moy_derap, moy_derap, round(moy_derap + 1.0, 1), "lower_better"),
    ]
    df_ref = pd.DataFrame(rows, columns=["code", "libelle", "unite", "moyenne_strate", "seuil_vert", "seuil_orange", "sens"])
    return df_ref, libelle_ref


SYNONYMES_HIST = {
    "annee": ["annee", "année", "exercice", "an", "year"],
    "statut": ["statut", "type_donnee", "nature", "source"],
    "etp": ["etp", "effectif_etp", "effectif_moyen", "effectifs_etp", "effectif_total", "nb_agents", "nb_salaries", "effectif"],
    "chapitre_012_ke": ["chapitre_012_ke", "chapitre_012", "masse_salariale_ke", "masse_salariale", "charges_de_personnel", "charges_personnel", "depenses_personnel", "remunerations_charges"],
    "absenteisme_pct": ["absenteisme_pct", "taux_absenteisme", "absenteisme", "taux_abs", "abs_pct"],
    "oeuvres_soc_eur": ["oeuvres_soc_eur", "action_sociale_eur", "oeuvres_sociales_eur", "psc_eur", "avantages_eur", "action_sociale_par_agent"],
    "formation_pct": ["formation_pct", "effort_formation_pct", "taux_formation", "part_formation_ms", "effort_formation"],
    "delai_recrut_j": ["delai_recrut_j", "delai_recrutement", "delai_moyen_recrutement", "duree_vacance_jours", "delai_jours"],
    "turnover_pct": ["turnover_pct", "taux_turnover", "turnover", "rotation_pct", "taux_rotation"],
    "score_rse": ["score_rse", "indice_rse", "rse_score", "transition_ecologique", "score_transition"],
    "score_marque_emp": ["score_marque_emp", "indice_marque_employeur", "marque_employeur", "score_attractivite", "attractivite"],
}

COLONNES_AUX_HIST = {
    "budget_formation_ke": ["budget_formation_ke", "budget_formation", "depenses_formation_ke", "depenses_formation"],
    "budget_action_sociale_ke": ["budget_action_sociale_ke", "budget_action_sociale", "oeuvres_sociales_ke", "action_sociale_ke"],
    "jours_absence": ["jours_absence", "nb_jours_absence", "jours_arret", "jours_absences"],
    "jours_theoriques": ["jours_theoriques", "jours_ouvres_theoriques", "jours_travailles_theoriques"],
}

SYNONYMES_INFRA = {
    "annee": ["annee", "année", "exercice", "an"],
    "mois": ["mois", "num_mois", "mois_num", "periode_mois"],
    "statut_mois": ["statut_mois", "statut", "nature_mois", "type_suivi"],
    "filiere": ["filiere", "filière", "service", "direction", "pole", "pôle", "etablissement", "établissement", "categorie", "metier", "métier"],
    "etp": ["etp", "effectif_etp", "effectif", "nb_agents", "nb_salaries", "effectif_mois"],
    "budget_vote_ke": ["budget_vote_ke", "budget_vote", "budget_primitif_ke", "budget_primitif", "budget_alloue_ke", "budget"],
    "depense_012_ke": ["depense_012_ke", "depenses_012_ke", "depense_012", "realise_ke", "realise", "paie_ke", "depense_mensuelle_ke", "depenses"],
    "absenteisme_pct": ["absenteisme_pct", "taux_absenteisme", "absenteisme", "taux_abs", "abs_pct"],
    "postes_vacants_90j": ["postes_vacants_90j", "postes_vacants", "vacances_90j", "emplois_vacants", "postes_non_pourvus"],
    "fins_cdd_30j": ["fins_cdd_30j", "fins_cdd", "cdd_echeance", "fin_contrat_30j", "fins_contrats"],
    "heures_sup": ["heures_sup", "heures_supplementaires", "h_sup", "hs", "heures_comp"],
}

COLONNES_AUX_INFRA = {
    "jours_absence": ["jours_absence", "nb_jours_absence", "jours_arret"],
    "jours_theoriques": ["jours_theoriques", "jours_travailles_theoriques", "jours_ouvres"],
}


def normaliser_nom_colonne(col: str) -> str:
    txt = unicodedata.normalize("NFKD", str(col or "")).encode("ascii", "ignore").decode("ascii")
    txt = txt.lower().strip()
    txt = re.sub(r"[^a-z0-9]+", "_", txt).strip("_")
    return txt


def convertir_serie_numerique(serie: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce")

    def _parse_val(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return np.nan
        s = str(v).strip()
        if not s or s.lower() in ("na", "n/a", "nan", "none", "-", "nc", "nd"):
            return np.nan
        s = s.replace("\u00a0", " ").replace(" ", "").replace("€", "").replace("%", "")
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
        try:
            return float(s)
        except ValueError:
            return np.nan

    return serie.apply(_parse_val)


def suggerer_mapping(df_brut: pd.DataFrame, mode: str = "historique") -> dict[str, str | None]:
    syn_map = SYNONYMES_HIST if mode == "historique" else SYNONYMES_INFRA
    aux_map = COLONNES_AUX_HIST if mode == "historique" else COLONNES_AUX_INFRA
    all_targets = {**syn_map, **aux_map}

    cols_norm = {col: normaliser_nom_colonne(col) for col in df_brut.columns}
    mapping: dict[str, str | None] = {}

    for cible, candidats in all_targets.items():
        choisie = None
        for col_orig, col_n in cols_norm.items():
            if col_n == cible or col_n in candidats:
                choisie = col_orig
                break
        if choisie is None:
            for col_orig, col_n in cols_norm.items():
                if any(cand and (cand in col_n or col_n in cand) for cand in candidats if len(cand) >= 4):
                    choisie = col_orig
                    break
        mapping[cible] = choisie

    return mapping


def preparer_dataframe_brut(
    df_brut: pd.DataFrame, mapping: dict[str, str | None], mode: str = "historique"
) -> tuple[pd.DataFrame, list[str]]:
    journal: list[str] = []
    out = pd.DataFrame()

    for cible, col_orig in mapping.items():
        if col_orig and col_orig in df_brut.columns:
            out[cible] = df_brut[col_orig]

    if mode == "historique":
        if "annee" not in out.columns:
            out["annee"] = 2025
            journal.append("Colonne 'annee' absente : valeur par défaut 2025 appliquée.")
        out["annee"] = convertir_serie_numerique(out["annee"])
        out = out[out["annee"].between(1990, 2100)].copy()
        out["annee"] = out["annee"].astype(int)

        if "statut" not in out.columns:
            out["statut"] = "Import brut"
        else:
            out["statut"] = out["statut"].fillna("Import brut").astype(str).str.strip()
            out.loc[out["statut"] == "", "statut"] = "Import brut"

        for col in [
            "etp",
            "chapitre_012_ke",
            "absenteisme_pct",
            "oeuvres_soc_eur",
            "formation_pct",
            "delai_recrut_j",
            "turnover_pct",
            "score_rse",
            "score_marque_emp",
            "budget_formation_ke",
            "budget_action_sociale_ke",
            "jours_absence",
            "jours_theoriques",
        ]:
            if col in out.columns:
                out[col] = convertir_serie_numerique(out[col])

        if "chapitre_012_ke" in out.columns and out["chapitre_012_ke"].dropna().median() > 100000:
            out["chapitre_012_ke"] = out["chapitre_012_ke"] / 1000.0
            journal.append("Masse salariale détectée en euros pleins : conversion automatique en k€.")

        if "budget_formation_ke" in out.columns and out["budget_formation_ke"].dropna().median() > 100000:
            out["budget_formation_ke"] = out["budget_formation_ke"] / 1000.0

        if "budget_action_sociale_ke" in out.columns and out["budget_action_sociale_ke"].dropna().median() > 100000:
            out["budget_action_sociale_ke"] = out["budget_action_sociale_ke"] / 1000.0

        if ("absenteisme_pct" not in out.columns or out["absenteisme_pct"].isna().all()) and {"jours_absence", "jours_theoriques"}.issubset(out.columns):
            mask = out["jours_theoriques"] > 0
            out.loc[mask, "absenteisme_pct"] = (out.loc[mask, "jours_absence"] / out.loc[mask, "jours_theoriques"]) * 100.0
            journal.append("Taux d'absentéisme calculé automatiquement depuis les jours d'absence et jours théoriques.")

        if ("formation_pct" not in out.columns or out["formation_pct"].isna().all()) and {"budget_formation_ke", "chapitre_012_ke"}.issubset(out.columns):
            mask = out["chapitre_012_ke"] > 0
            out.loc[mask, "formation_pct"] = (out.loc[mask, "budget_formation_ke"] / out.loc[mask, "chapitre_012_ke"]) * 100.0
            journal.append("Effort de formation (% MS) calculé automatiquement depuis le budget formation.")

        if ("oeuvres_soc_eur" not in out.columns or out["oeuvres_soc_eur"].isna().all()) and {"budget_action_sociale_ke", "etp"}.issubset(out.columns):
            mask = out["etp"] > 0
            out.loc[mask, "oeuvres_soc_eur"] = (out.loc[mask, "budget_action_sociale_ke"] * 1000.0) / out.loc[mask, "etp"]
            journal.append("Budget œuvres sociales / action sociale (€/pers.) calculé automatiquement depuis le budget et l'effectif.")

        defaults_hist = {
            "etp": 0.0,
            "chapitre_012_ke": 0.0,
            "absenteisme_pct": 0.0,
            "oeuvres_soc_eur": 0.0,
            "formation_pct": 0.0,
            "delai_recrut_j": 0.0,
            "turnover_pct": 0.0,
            "score_rse": 50.0,
            "score_marque_emp": 50.0,
        }
        for col, val in defaults_hist.items():
            out[col] = out[col].fillna(val) if col in out.columns else val

        return out[COLONNES_HIST].sort_values("annee").reset_index(drop=True), journal

    else:
        if "annee" not in out.columns:
            out["annee"] = 2026
            journal.append("Colonne 'annee' absente : exercice 2026 appliqué par défaut.")
        out["annee"] = convertir_serie_numerique(out["annee"])

        if "mois" not in out.columns:
            out["mois"] = 1
            journal.append("Colonne 'mois' absente : mois 1 appliqué par défaut.")
        out["mois"] = convertir_serie_numerique(out["mois"])

        if "filiere" not in out.columns:
            out["filiere"] = "Périmètre global"
            journal.append("Colonne 'filiere/service' absente : regroupement 'Périmètre global' appliqué.")
        else:
            out["filiere"] = out["filiere"].fillna("").astype(str).str.strip()
            out = out[~out["filiere"].str.lower().isin(["", "total", "total general", "total général", "ensemble"])].copy()

        out = out[out["annee"].between(1990, 2100) & out["mois"].between(1, 12)].copy()
        out["annee"] = out["annee"].astype(int)
        out["mois"] = out["mois"].astype(int)

        if "statut_mois" not in out.columns:
            out["statut_mois"] = out["mois"].apply(lambda m: "Réalisé" if int(m) <= 11 else "Atterrissage (Proj.)")
        else:
            out["statut_mois"] = out["statut_mois"].fillna("Réalisé").astype(str).str.strip()

        for col in ["etp", "budget_vote_ke", "depense_012_ke", "absenteisme_pct", "postes_vacants_90j", "fins_cdd_30j", "heures_sup", "jours_absence", "jours_theoriques"]:
            if col in out.columns:
                out[col] = convertir_serie_numerique(out[col])

        for mcol in ("budget_vote_ke", "depense_012_ke"):
            if mcol in out.columns and out[mcol].dropna().median() > 100000:
                out[mcol] = out[mcol] / 1000.0
                journal.append(f"Colonne '{mcol}' détectée en euros pleins : conversion automatique en k€.")

        if ("absenteisme_pct" not in out.columns or out["absenteisme_pct"].isna().all()) and {"jours_absence", "jours_theoriques"}.issubset(out.columns):
            mask = out["jours_theoriques"] > 0
            out.loc[mask, "absenteisme_pct"] = (out.loc[mask, "jours_absence"] / out.loc[mask, "jours_theoriques"]) * 100.0
            journal.append("Taux d'absentéisme mensuel calculé depuis les jours d'absence et jours théoriques.")

        float_defaults = {"etp": 0.0, "budget_vote_ke": 0.0, "depense_012_ke": 0.0, "absenteisme_pct": 0.0}
        int_defaults = {"postes_vacants_90j": 0, "fins_cdd_30j": 0, "heures_sup": 0}

        for c, d in float_defaults.items():
            out[c] = out[c].fillna(d) if c in out.columns else d
        for c, d in int_defaults.items():
            out[c] = out[c].fillna(d).round().astype(int) if c in out.columns else d

        return out[COLONNES_INFRA].sort_values(["annee", "mois", "filiere"]).reset_index(drop=True), journal


@st.cache_resource
def get_supabase() -> Client:
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


def seed_infra_2026_if_empty(sb: Client, org_id: str = "demo_val_d_ille") -> None:
    check = (
        sb.table("gouv_infra_mensuel")
        .select("id", count="exact")
        .eq("organisation_id", org_id)
        .limit(1)
        .execute()
    )
    if check.count and check.count > 0:
        return

    filieres = [
        ("Technique & Voirie", 78.0, 3150.0, 12.1, 6, 3),
        ("Animation, Enfance & Scolaire", 62.0, 2420.0, 11.2, 4, 5),
        ("Administrative", 46.0, 2290.0, 6.8, 2, 1),
        ("Médico-sociale (CCAS)", 24.0, 1180.0, 11.6, 3, 2),
        ("Police Municipale", 11.0, 610.0, 7.4, 1, 0),
    ]
    saison_abs = [1.12, 1.15, 1.05, 0.95, 0.90, 0.92, 0.80, 0.75, 0.95, 1.08, 1.18, 1.15]
    saison_paie = [0.98, 0.98, 0.99, 0.99, 1.00, 1.04, 0.99, 0.98, 0.99, 1.00, 1.02, 1.04]

    payload = []
    for filiere, etp, budget_an, abs_base, vacants, fins_cdd in filieres:
        for mois in range(1, 13):
            budget_m = budget_an / 12.0
            derive = 1.024 if ("Technique" in filiere or "Animation" in filiere) else 1.004
            payload.append(
                {
                    "organisation_id": org_id,
                    "annee": 2026,
                    "mois": mois,
                    "statut_mois": "Réalisé DSN" if mois <= 11 else "Atterrissage (Proj.)",
                    "filiere": filiere,
                    "etp": etp,
                    "budget_vote_ke": round(budget_m, 2),
                    "depense_012_ke": round(budget_m * saison_paie[mois - 1] * derive, 2),
                    "absenteisme_pct": round(abs_base * saison_abs[mois - 1], 2),
                    "postes_vacants_90j": vacants if mois >= 10 else max(0, vacants - 1),
                    "fins_cdd_30j": fins_cdd if mois == 11 else 0,
                    "heures_sup": int(etp * (3.8 if "Technique" in filiere else 1.5) * saison_abs[mois - 1]),
                }
            )
    sb.table("gouv_infra_mensuel").insert(payload).execute()


def lister_organisations(user_email: str | None = None, est_admin: bool | None = None) -> list[str]:
    sb = get_supabase()
    email, admin = _contexte_utilisateur(user_email, est_admin)
    orgs = {"demo_val_d_ille"}

    for table_name in ("gouv_rsu_historique", "gouv_infra_mensuel", "gouv_plans_action"):
        q = sb.table(table_name).select("organisation_id, owner_email")
        if not admin and email:
            q = q.eq("owner_email", email)
        rows = q.execute().data or []
        for r in rows:
            if r.get("organisation_id"):
                orgs.add(str(r["organisation_id"]))
    return sorted(orgs)


@st.cache_data(ttl=60)
def _charger_donnees_socle_cache(
    org_id: str, email_filtre: str | None, is_admin: bool
) -> tuple[pd.DataFrame, pd.DataFrame]:
    sb = get_supabase()
    if org_id == "demo_val_d_ille":
        seed_infra_2026_if_empty(sb, org_id)

    q_hist = sb.table("gouv_rsu_historique").select("*").eq("organisation_id", org_id)
    q_infra = sb.table("gouv_infra_mensuel").select("*").eq("organisation_id", org_id)

    if org_id != "demo_val_d_ille" and not is_admin and email_filtre:
        q_hist = q_hist.eq("owner_email", email_filtre)
        q_infra = q_infra.eq("owner_email", email_filtre)

    df_hist = pd.DataFrame(q_hist.order("annee").execute().data)
    df_infra = pd.DataFrame(q_infra.execute().data)

    text_cols = {"organisation_id", "owner_email", "statut", "statut_mois", "filiere"}
    for df in (df_hist, df_infra):
        if not df.empty:
            for col in df.columns:
                if col not in text_cols:
                    df[col] = pd.to_numeric(df[col], errors="coerce")

    return df_hist, df_infra


def charger_donnees_socle(
    org_id: str = "demo_val_d_ille",
    user_email: str | None = None,
    est_admin: bool | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    email, admin = _contexte_utilisateur(user_email, est_admin)
    return _charger_donnees_socle_cache(org_id, email, admin)


def lister_onglets_excel(uploaded_file) -> list[str]:
    name = uploaded_file.name.lower()
    if name.endswith(".xlsx") or name.endswith(".xls"):
        excel_file = pd.ExcelFile(io.BytesIO(uploaded_file.getvalue()))
        return list(excel_file.sheet_names)
    return []


def _extraire_df_depuis_docx(raw_bytes: bytes) -> pd.DataFrame:
    if Document is None:
        return pd.DataFrame(
            {"extrait_word": ["Module python-docx non installé : ajoutez python-docx>=1.1.0 dans requirements.txt."]}
        )

    doc = Document(io.BytesIO(raw_bytes))

    for table in doc.tables:
        lignes_nettoyees = []
        for row in table.rows:
            vals = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(vals):
                lignes_nettoyees.append(vals)

        if len(lignes_nettoyees) >= 2:
            headers = lignes_nettoyees[0]
            headers_uniques = []
            compteur = {}
            for idx_h, h in enumerate(headers):
                nom_base = h if h else f"colonne_{idx_h + 1}"
                nb = compteur.get(nom_base, 0) + 1
                compteur[nom_base] = nb
                headers_uniques.append(nom_base if nb == 1 else f"{nom_base}_{nb}")

            data_rows = []
            for r in lignes_nettoyees[1:]:
                if len(r) < len(headers_uniques):
                    r = r + [""] * (len(headers_uniques) - len(r))
                elif len(r) > len(headers_uniques):
                    r = r[: len(headers_uniques)]
                data_rows.append(r)

            df_tab = pd.DataFrame(data_rows, columns=headers_uniques)
            df_tab.columns = [str(c).strip() for c in df_tab.columns]
            if not df_tab.empty:
                return df_tab

    paras = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    if paras:
        return pd.DataFrame({"extrait_word": paras})

    return pd.DataFrame({"extrait_word": ["Document Word vide ou sans texte lisible"]})


def lire_fichier_upload(uploaded_file, sheet_name: str | None = None) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    raw_bytes = uploaded_file.getvalue()

    if name.endswith(".docx"):
        return _extraire_df_depuis_docx(raw_bytes)
    elif name.endswith(".xlsx") or name.endswith(".xls"):
        excel_file = pd.ExcelFile(io.BytesIO(raw_bytes))
        cible_onglet = sheet_name if (sheet_name in excel_file.sheet_names) else excel_file.sheet_names[0]
        df = pd.read_excel(excel_file, sheet_name=cible_onglet)
    else:
        raw_txt = raw_bytes.decode("utf-8-sig", errors="replace")
        premiere_ligne = raw_txt.splitlines()[0] if raw_txt.splitlines() else ";"
        sep = ";" if premiere_ligne.count(";") >= premiere_ligne.count(",") else ","
        df = pd.read_csv(io.BytesIO(raw_bytes), sep=sep)

    df.columns = [str(c).strip() for c in df.columns]
    return df


def enregistrer_historique_canonique(
    df_canon: pd.DataFrame,
    org_id: str,
    user_email: str | None = None,
    est_admin: bool | None = None,
) -> int:
    sb = get_supabase()
    email, admin = _contexte_utilisateur(user_email, est_admin)

    if org_id == "demo_val_d_ille" and not admin:
        st.error("La base de démonstration 'demo_val_d_ille' est protégée. Créez votre propre identifiant de structure avant d'importer.")
        return 0

    annees_a_remplacer = [int(a) for a in df_canon["annee"].unique()]
    if annees_a_remplacer:
        q_del = sb.table("gouv_rsu_historique").delete().eq("organisation_id", org_id).in_("annee", annees_a_remplacer)
        if not admin and email:
            q_del = q_del.eq("owner_email", email)
        q_del.execute()

    num_cols = [c for c in COLONNES_HIST if c not in ("annee", "statut")]
    payload = []
    for _, row in df_canon.iterrows():
        item = {"organisation_id": org_id, "annee": int(row["annee"]), "statut": str(row["statut"])}
        if email:
            item["owner_email"] = email
        for c in num_cols:
            item[c] = float(row[c])
        payload.append(item)

    if payload:
        sb.table("gouv_rsu_historique").insert(payload).execute()
    _charger_donnees_socle_cache.clear()
    return len(payload)


def enregistrer_mensuel_canonique(
    df_canon: pd.DataFrame,
    org_id: str,
    user_email: str | None = None,
    est_admin: bool | None = None,
) -> int:
    sb = get_supabase()
    email, admin = _contexte_utilisateur(user_email, est_admin)

    if org_id == "demo_val_d_ille" and not admin:
        st.error("La base de démonstration 'demo_val_d_ille' est protégée. Créez votre propre identifiant de structure avant d'importer.")
        return 0

    annees_a_remplacer = [int(a) for a in df_canon["annee"].unique()]
    if annees_a_remplacer:
        q_del = sb.table("gouv_infra_mensuel").delete().eq("organisation_id", org_id).in_("annee", annees_a_remplacer)
        if not admin and email:
            q_del = q_del.eq("owner_email", email)
        q_del.execute()

    float_cols = ["etp", "budget_vote_ke", "depense_012_ke", "absenteisme_pct"]
    int_cols = ["postes_vacants_90j", "fins_cdd_30j", "heures_sup"]

    payload = []
    for _, row in df_canon.iterrows():
        item = {
            "organisation_id": org_id,
            "annee": int(row["annee"]),
            "mois": int(row["mois"]),
            "statut_mois": str(row["statut_mois"]),
            "filiere": str(row["filiere"]),
        }
        if email:
            item["owner_email"] = email
        for c in float_cols:
            item[c] = float(row[c])
        for c in int_cols:
            item[c] = int(row[c])
        payload.append(item)

    for i in range(0, len(payload), 200):
        sb.table("gouv_infra_mensuel").insert(payload[i : i + 200]).execute()

    _charger_donnees_socle_cache.clear()
    return len(payload)


def lister_plans_action(
    org_id: str = "demo_val_d_ille",
    user_email: str | None = None,
    est_admin: bool | None = None,
) -> pd.DataFrame:
    sb = get_supabase()
    email, admin = _contexte_utilisateur(user_email, est_admin)

    try:
        q = (
            sb.table("gouv_plans_action")
            .select(
                "id, date_creation, filiere, indicateur_cible, action_libelle, "
                "responsable, statut, budget_estime_ke, gain_estime_ke, owner_email"
            )
            .eq("organisation_id", org_id)
        )
        if org_id != "demo_val_d_ille" and not admin and email:
            q = q.eq("owner_email", email)
        data = q.order("id", desc=True).execute().data
    except Exception:
        q = (
            sb.table("gouv_plans_action")
            .select("id, date_creation, filiere, indicateur_cible, action_libelle, responsable, statut")
            .eq("organisation_id", org_id)
        )
        data = q.order("id", desc=True).execute().data

    df = pd.DataFrame(data or [])
    if not df.empty:
        for col in ("budget_estime_ke", "gain_estime_ke"):
            if col not in df.columns:
                df[col] = 0.0
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    return df


def ajouter_plan_action(
    filiere: str,
    ind: str,
    libelle: str,
    resp: str,
    statut: str,
    org_id: str = "demo_val_d_ille",
    budget_estime_ke: float = 0.0,
    gain_estime_ke: float = 0.0,
    user_email: str | None = None,
    est_admin: bool | None = None,
) -> None:
    sb = get_supabase()
    email, admin = _contexte_utilisateur(user_email, est_admin)

    if org_id == "demo_val_d_ille" and not admin:
        st.warning("La base de démonstration 'demo_val_d_ille' est en lecture seule. Créez votre propre structure pour enregistrer vos actions.")
        return

    payload_complet = {
        "organisation_id": org_id,
        "filiere": filiere,
        "indicateur_cible": ind,
        "action_libelle": libelle,
        "responsable": resp,
        "statut": statut,
        "budget_estime_ke": float(budget_estime_ke),
        "gain_estime_ke": float(gain_estime_ke),
    }
    if email:
        payload_complet["owner_email"] = email

    try:
        sb.table("gouv_plans_action").insert(payload_complet).execute()
    except Exception:
        payload_base = {
            k: v
            for k, v in payload_complet.items()
            if k not in ("budget_estime_ke", "gain_estime_ke")
        }
        sb.table("gouv_plans_action").insert(payload_base).execute()


def lister_structures_admin() -> pd.DataFrame:
    """Retourne la vue d'ensemble de toutes les structures et propriétaires (Admin)."""
    sb = get_supabase()
    stats: dict[tuple[str, str], dict[str, int]] = {}

    for cle, table_name in (
        ("hist", "gouv_rsu_historique"),
        ("infra", "gouv_infra_mensuel"),
        ("plans", "gouv_plans_action"),
    ):
        rows = sb.table(table_name).select("organisation_id, owner_email").execute().data or []
        for r in rows:
            org = str(r.get("organisation_id") or "")
            owner = str(r.get("owner_email") or "Partagé / Non attribué")
            if not org:
                continue
            stats.setdefault((org, owner), {"hist": 0, "infra": 0, "plans": 0})
            stats[(org, owner)][cle] += 1

    lignes = [
        {
            "Structure": org,
            "Propriétaire": owner,
            "RSU (lignes)": v["hist"],
            "Mensuel (lignes)": v["infra"],
            "Plans d'action": v["plans"],
        }
        for (org, owner), v in sorted(stats.items())
    ]
    return pd.DataFrame(lignes)


def supprimer_donnees_organisation(org_id: str, owner_email: str | None = None) -> dict[str, int]:
    """Supprime toutes les données d'une structure (action réservée à l'administrateur)."""
    sb = get_supabase()
    supprimes = {"gouv_rsu_historique": 0, "gouv_infra_mensuel": 0, "gouv_plans_action": 0}

    for table_name in supprimes:
        q = sb.table(table_name).delete().eq("organisation_id", org_id)
        if owner_email and owner_email != "Partagé / Non attribué":
            q = q.eq("owner_email", owner_email)
        res = q.execute()
        supprimes[table_name] = len(res.data or [])

    _charger_donnees_socle_cache.clear()
    return supprimes


def afficher_panneau_admin_donnees(utilisateur: dict) -> None:
    """Affiche dans la barre latérale le panneau d'administration et d'effacement des données."""
    if not utilisateur.get("est_admin"):
        return

    with st.sidebar.expander("🛡️ Admin — Gestion & Purge données", expanded=False):
        df_admin = lister_structures_admin()
        if df_admin.empty:
            st.caption("Aucune donnée enregistrée.")
            return

        st.dataframe(df_admin, use_container_width=True, hide_index=True)

        options = [
            f"{row['Structure']} ({row['Propriétaire']})"
            for _, row in df_admin.iterrows()
        ]
        choix = st.selectbox("Dossier à supprimer :", options, key="admin_select_purge")
        idx = options.index(choix)
        org_cible = str(df_admin.iloc[idx]["Structure"])
        owner_cible = str(df_admin.iloc[idx]["Propriétaire"])

        confirmer = st.checkbox(
            f"Confirmer la suppression définitive de « {org_cible} »",
            key="admin_confirm_purge",
        )
        if st.button("🗑️ Effacer ces données", type="primary", disabled=not confirmer, key="admin_btn_purge"):
            bilan = supprimer_donnees_organisation(org_cible, owner_cible)
            total = sum(bilan.values())
            st.success(f"{total} enregistrement(s) supprimé(s) pour « {org_cible} ».")
            st.rerun()
