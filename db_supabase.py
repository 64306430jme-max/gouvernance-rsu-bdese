import pandas as pd
import streamlit as st
from supabase import Client, create_client


@st.cache_resource
def get_supabase() -> Client:
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


def seed_infra_2026_if_empty(sb: Client, org_id: str = "demo_val_d_ille") -> None:
    """Remplit automatiquement les 60 lignes mensuelles 2026 au tout premier lancement."""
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
    saison_paie = [0.98, 1.00, 0.99, 0.99, 1.00, 1.04, 0.99, 0.98, 0.99, 1.00, 1.02, 1.04]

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


@st.cache_data(ttl=300)
def charger_donnees_socle(org_id: str = "demo_val_d_ille") -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    sb = get_supabase()
    seed_infra_2026_if_empty(sb, org_id)

    df_ref = pd.DataFrame(sb.table("gouv_ref_strate").select("*").execute().data)
    df_hist = pd.DataFrame(
        sb.table("gouv_rsu_historique").select("*").eq("organisation_id", org_id).order("annee").execute().data
    )
    df_infra = pd.DataFrame(
        sb.table("gouv_infra_mensuel").select("*").eq("organisation_id", org_id).eq("annee", 2026).execute().data
    )

    text_cols = {"code", "libelle", "unite", "sens", "organisation_id", "statut", "statut_mois", "filiere"}
    for df in (df_ref, df_hist, df_infra):
        for col in df.columns:
            if col not in text_cols:
                df[col] = pd.to_numeric(df[col], errors="coerce")

    return df_ref, df_hist, df_infra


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
