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


@st.cache_resource
def get_supabase() -> Client:
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


def seed_infra_2026_if_empty(sb: Client, org_id: str = "demo_val_d_ille") -> None:
    """Remplit automatiquement les 60 lignes mensuelles 2026 de démo si la table est vide pour cet org_id."""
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
        # Détection automatique séparateur ; ou ,
        raw = uploaded_file.getvalue().decode("utf-8-sig", errors="replace")
        sep = ";" if raw.splitlines()[0].count(";") > raw.splitlines()[0].count(",") else ","
        df = pd.read_csv(uploaded_file, sep=sep)
    df.columns = [str(c).strip().lower() for c in df.columns]
    return df


def importer_historique_annuel(df_upload: pd.DataFrame, org_id: str) -> int:
    """Remplace les lignes historiques existantes de org_id pour les années présentes dans le fichier."""
    sb = get_supabase()
    df = df_upload.copy()
    df["annee"] = pd.to_numeric(df["annee"], errors="coerce").astype("Int64")
    df = df.dropna(subset=["annee"])
    if "statut" not in df.columns:
        df["statut"] = "Historique RSU"
    else:
        df["statut"] = df["statut"].fillna("Historique RSU").astype(str)

    num_cols = [c for c in COLONNES_HIST if c not in ("annee", "statut")]
    for c in num_cols:
        if c not in df.columns:
            df[c] = 0.0
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)

    annees_a_remplacer = [int(a) for a in df["annee"].unique()]
    if annees_a_remplacer:
        sb.table("gouv_rsu_historique").delete().eq("organisation_id", org_id).in_("annee", annees_a_remplacer).execute()

    payload = []
    for _, row in df.iterrows():
        item = {"organisation_id": org_id, "annee": int(row["annee"]), "statut": str(row["statut"])}
        for c in num_cols:
            item[c] = float(row[c])
        payload.append(item)

    if payload:
        sb.table("gouv_rsu_historique").insert(payload).execute()
    return len(payload)


def importer_suivi_mensuel(df_upload: pd.DataFrame, org_id: str) -> int:
    """Remplace les lignes mensuelles de org_id pour les années présentes dans le fichier."""
    sb = get_supabase()
    df = df_upload.copy()
    df["annee"] = pd.to_numeric(df["annee"], errors="coerce").astype("Int64")
    df["mois"] = pd.to_numeric(df["mois"], errors="coerce").astype("Int64")
    df = df.dropna(subset=["annee", "mois", "filiere"])

    if "statut_mois" not in df.columns:
        df["statut_mois"] = df["mois"].apply(lambda m: "Réalisé DSN" if int(m) <= 11 else "Atterrissage (Proj.)")
    else:
        df["statut_mois"] = df["statut_mois"].fillna("Réalisé DSN").astype(str)

    df["filiere"] = df["filiere"].astype(str).str.strip()

    float_cols = ["etp", "budget_vote_ke", "depense_012_ke", "absenteisme_pct"]
    int_cols = ["postes_vacants_90j", "fins_cdd_30j", "heures_sup"]

    for c in float_cols:
        if c not in df.columns:
            df[c] = 0.0
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)

    for c in int_cols:
        if c not in df.columns:
            df[c] = 0
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)

    annees_a_remplacer = [int(a) for a in df["annee"].unique()]
    if annees_a_remplacer:
        sb.table("gouv_infra_mensuel").delete().eq("organisation_id", org_id).in_("annee", annees_a_remplacer).execute()

    payload = []
    for _, row in df.iterrows():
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

    # Insertion par lots de 200 lignes pour éviter tout dépassement de requête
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
