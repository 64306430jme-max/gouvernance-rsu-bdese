import re
import unicodedata
import numpy as np
import pandas as pd
import streamlit as st
from supabase import Client, create_client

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

# Synonymes fréquents dans les fichiers bruts SIRH, paie, RSU, BDESE ou budgets
SYNONYMES_HIST = {
    "annee": ["annee", "année", "exercice", "an", "year"],
    "statut": ["statut", "type_donnee", "nature", "source"],
    "etp": ["etp", "effectif_etp", "effectif_moyen", "effectifs_etp", "effectif_total", "nb_agents", "effectif"],
    "chapitre_012_ke": [
        "chapitre_012_ke",
        "chapitre_012",
        "masse_salariale_ke",
        "masse_salariale",
        "charges_de_personnel",
        "charges_personnel",
        "depenses_personnel",
        "remunerations_charges",
    ],
    "absenteisme_pct": [
        "absenteisme_pct",
        "taux_absenteisme",
        "absenteisme",
        "taux_abs",
        "abs_pct",
    ],
    "oeuvres_soc_eur": [
        "oeuvres_soc_eur",
        "action_sociale_eur",
        "oeuvres_sociales_eur",
        "psc_eur",
        "action_sociale_par_agent",
    ],
    "formation_pct": [
        "formation_pct",
        "effort_formation_pct",
        "taux_formation",
        "part_formation_ms",
        "effort_formation",
    ],
    "delai_recrut_j": [
        "delai_recrut_j",
        "delai_recrutement",
        "delai_moyen_recrutement",
        "duree_vacance_jours",
        "delai_jours",
    ],
    "turnover_pct": [
        "turnover_pct",
        "taux_turnover",
        "turnover",
        "rotation_pct",
        "taux_rotation",
    ],
    "score_rse": [
        "score_rse",
        "indice_rse",
        "rse_score",
        "transition_ecologique",
        "score_transition",
    ],
    "score_marque_emp": [
        "score_marque_emp",
        "indice_marque_employeur",
        "marque_employeur",
        "score_attractivite",
        "attractivite",
    ],
}

# Colonnes brutes supplémentaires pouvant servir à calculer un ratio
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
    "filiere": ["filiere", "filière", "service", "direction", "pole", "pôle", "categorie", "metier", "métier"],
    "etp": ["etp", "effectif_etp", "effectif", "nb_agents", "effectif_mois"],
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
        # Si virgule décimale (ex. "10,25" ou "1.250,50")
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
    """Propose automatiquement une correspondance entre les colonnes cibles et celles du fichier brut."""
    syn_map = SYNONYMES_HIST if mode == "historique" else SYNONYMES_INFRA
    aux_map = COLONNES_AUX_HIST if mode == "historique" else COLONNES_AUX_INFRA
    all_targets = {**syn_map, **aux_map}

    cols_norm = {col: normaliser_nom_colonne(col) for col in df_brut.columns}
    mapping: dict[str, str | None] = {}

    for cible, candidats in all_targets.items():
        choisie = None
        # 1. Correspondance exacte normalisée
        for col_orig, col_n in cols_norm.items():
            if col_n == cible or col_n in candidats:
                choisie = col_orig
                break
        # 2. Correspondance partielle si pas trouvée
        if choisie is None:
            for col_orig, col_n in cols_norm.items():
                if any(cand and (cand in col_n or col_n in cand) for cand in candidats if len(cand) >= 4):
                    choisie = col_orig
                    break
        mapping[cible] = choisie

    return mapping


def preparer_dataframe_brut(df_brut: pd.DataFrame, mapping: dict[str, str | None], mode: str = "historique") -> tuple[pd.DataFrame, list[str]]:
    """Transforme un fichier brut en DataFrame canonique et retourne le journal des conversions appliquées."""
    journal: list[str] = []
    out = pd.DataFrame()

    # Copie des colonnes mappées
    for cible, col_orig in mapping.items():
        if col_orig and col_orig in df_brut.columns:
            out[cible] = df_brut[col_orig]

    if mode == "historique":
        if "annee" not in out.columns:
            out["annee"] = 2025
            journal.append("Colonne 'annee' absente : valeur par défaut 2025 appliquée.")
        out["annee"] = convertir_serie_numerique(out["annee"])
        # Filtrer les lignes d'année invalide ou de total/moyenne
        out = out[out["annee"].between(1990, 2100)].copy()
        out["annee"] = out["annee"].astype(int)

        if "statut" not in out.columns:
            out["statut"] = "Import brut RSU/BDESE"
        else:
            out["statut"] = out["statut"].fillna("Import brut RSU/BDESE").astype(str).str.strip()
            out.loc[out["statut"] == "", "statut"] = "Import brut RSU/BDESE"

        for col in ["etp", "chapitre_012_ke", "absenteisme_pct", "oeuvres_soc_eur", "formation_pct", "delai_recrut_j", "turnover_pct", "score_rse", "score_marque_emp", "budget_formation_ke", "budget_action_sociale_ke", "jours_absence", "jours_theoriques"]:
            if col in out.columns:
                out[col] = convertir_serie_numerique(out[col])

        # Détection d'une masse salariale exprimée en euros pleins plutôt qu'en k€
        if "chapitre_012_ke" in out.columns and out["chapitre_012_ke"].dropna().median() > 100000:
            out["chapitre_012_ke"] = out["chapitre_012_ke"] / 1000.0
            journal.append("Masse salariale détectée en euros pleins : conversion automatique en k€ (division par 1 000).")

        if "budget_formation_ke" in out.columns and out["budget_formation_ke"].dropna().median() > 100000:
            out["budget_formation_ke"] = out["budget_formation_ke"] / 1000.0
            journal.append("Budget formation détecté en euros pleins : conversion en k€.")

        if "budget_action_sociale_ke" in out.columns and out["budget_action_sociale_ke"].dropna().median() > 100000:
            out["budget_action_sociale_ke"] = out["budget_action_sociale_ke"] / 1000.0
            journal.append("Budget action sociale détecté en euros pleins : conversion en k€.")

        # Calculs dérivés si les ratios ne sont pas directement fournis
        if ("absenteisme_pct" not in out.columns or out["absenteisme_pct"].isna().all()) and {"jours_absence", "jours_theoriques"}.issubset(out.columns):
            mask = out["jours_theoriques"] > 0
            out.loc[mask, "absenteisme_pct"] = (out.loc[mask, "jours_absence"] / out.loc[mask, "jours_theoriques"]) * 100.0
            journal.append("Taux d'absentéisme calculé automatiquement à partir des jours d'absence et jours théoriques.")

        if ("formation_pct" not in out.columns or out["formation_pct"].isna().all()) and {"budget_formation_ke", "chapitre_012_ke"}.issubset(out.columns):
            mask = out["chapitre_012_ke"] > 0
            out.loc[mask, "formation_pct"] = (out.loc[mask, "budget_formation_ke"] / out.loc[mask, "chapitre_012_ke"]) * 100.0
            journal.append("Effort de formation (% MS) calculé automatiquement depuis le budget formation et la masse salariale.")

        if ("oeuvres_soc_eur" not in out.columns or out["oeuvres_soc_eur"].isna().all()) and {"budget_action_sociale_ke", "etp"}.issubset(out.columns):
            mask = out["etp"] > 0
            out.loc[mask, "oeuvres_soc_eur"] = (out.loc[mask, "budget_action_sociale_ke"] * 1000.0) / out.loc[mask, "etp"]
            journal.append("Action sociale par agent (€/agent) calculée automatiquement depuis le budget action sociale et l'ETP.")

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
            if col not in out.columns:
                out[col] = val
            else:
                out[col] = out[col].fillna(val)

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
            # Exclure les lignes récapitulatives de type 'Total'
            out = out[~out["filiere"].str.lower().isin(["", "total", "total general", "total général", "ensemble"])].copy()

        out = out[out["annee"].between(1990, 2100) & out["mois"].between(1, 12)].copy()
        out["annee"] = out["annee"].astype(int)
        out["mois"] = out["mois"].astype(int)

        if "statut_mois" not in out.columns:
            out["statut_mois"] = out["mois"].apply(lambda m: "Réalisé DSN" if int(m) <= 11 else "Atterrissage (Proj.)")
        else:
            out["statut_mois"] = out["statut_mois"].fillna("Réalisé DSN").astype(str).str.strip()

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


def lister_organisations() -> list[str]:
    sb = get_supabase()
    orgs = {"demo_val_d_ille"}
    for table_name in ("gouv_rsu_historique", "gouv_infra_mensuel", "gouv_plans_action"):
        rows = sb.table(table_name).select("organisation_id").execute().data or []
        for r in rows:
            if r.get("organisation_id"):
                orgs.add(str(r["organisation_id"]))
    return sorted(orgs)


@st.cache_data(ttl=60)
def charger_donnees_socle(org_id: str = "demo_val_d_ille") -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    sb = get_supabase()
    if org_id == "demo_val_d_ille":
        seed_infra_2026_if_empty(sb, org_id)

    df_ref = pd.DataFrame(sb.table("gouv_ref_strate").select("*").execute().data)
    df_hist = pd.DataFrame(
        sb.table("gouv_rsu_historique").select("*").eq("organisation_id", org_id).order("annee").execute().data
    )
    df_infra = pd.DataFrame(
        sb.table("gouv_infra_mensuel").select("*").eq("organisation_id", org_id).execute().data
    )

    text_cols = {"code", "libelle", "unite", "sens", "organisation_id", "statut", "statut_mois", "filiere"}
    for df in (df_ref, df_hist, df_infra):
        if not df.empty:
            for col in df.columns:
                if col not in text_cols:
                    df[col] = pd.to_numeric(df[col], errors="coerce")

    return df_ref, df_hist, df_infra


def lire_fichier_upload(uploaded_file) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    if name.endswith(".xlsx") or name.endswith(".xls"):
        df = pd.read_excel(uploaded_file)
    else:
        raw = uploaded_file.getvalue().decode("utf-8-sig", errors="replace")
        premiere_ligne = raw.splitlines()[0] if raw.splitlines() else ";"
        sep = ";" if premiere_ligne.count(";") >= premiere_ligne.count(",") else ","
        df = pd.read_csv(uploaded_file, sep=sep)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def enregistrer_historique_canonique(df_canon: pd.DataFrame, org_id: str) -> int:
    sb = get_supabase()
    annees_a_remplacer = [int(a) for a in df_canon["annee"].unique()]
    if annees_a_remplacer:
        sb.table("gouv_rsu_historique").delete().eq("organisation_id", org_id).in_("annee", annees_a_remplacer).execute()

    num_cols = [c for c in COLONNES_HIST if c not in ("annee", "statut")]
    payload = []
    for _, row in df_canon.iterrows():
        item = {"organisation_id": org_id, "annee": int(row["annee"]), "statut": str(row["statut"])}
        for c in num_cols:
            item[c] = float(row[c])
        payload.append(item)

    if payload:
        sb.table("gouv_rsu_historique").insert(payload).execute()
    return len(payload)


def enregistrer_mensuel_canonique(df_canon: pd.DataFrame, org_id: str) -> int:
    sb = get_supabase()
    annees_a_remplacer = [int(a) for a in df_canon["annee"].unique()]
    if annees_a_remplacer:
        sb.table("gouv_infra_mensuel").delete().eq("organisation_id", org_id).in_("annee", annees_a_remplacer).execute()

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
        for c in float_cols:
            item[c] = float(row[c])
        for c in int_cols:
            item[c] = int(row[c])
        payload.append(item)

    for i in range(0, len(payload), 200):
        sb.table("gouv_infra_mensuel").insert(payload[i : i + 200]).execute()

    return len(payload)


def lister_plans_action(org_id: str = "demo_val_d_ille") -> pd.DataFrame:
    sb = get_supabase()
    data = (
        sb.table("gouv_plans_action")
        .select("id, date_creation, filiere, indicateur_cible, action_libelle, responsable, statut")
        .eq("organisation_id", org_id)
        .order("id", desc=True)
        .execute()
        .data
    )
    return pd.DataFrame(data)


def ajouter_plan_action(
    filiere: str, ind: str, libelle: str, resp: str, statut: str, org_id: str = "demo_val_d_ille"
) -> None:
    sb = get_supabase()
    sb.table("gouv_plans_action").insert(
        {
            "organisation_id": org_id,
            "filiere": filiere,
            "indicateur_cible": ind,
            "action_libelle": libelle,
            "responsable": resp,
            "statut": statut,
        }
    ).execute()
