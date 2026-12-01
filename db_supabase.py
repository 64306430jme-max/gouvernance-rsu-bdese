def lister_plans_action(org_id: str = "demo_val_d_ille") -> pd.DataFrame:
    sb = get_supabase()
    try:
        data = (
            sb.table("gouv_plans_action")
            .select(
                "id, date_creation, filiere, indicateur_cible, action_libelle, "
                "responsable, statut, budget_estime_ke, gain_estime_ke"
            )
            .eq("organisation_id", org_id)
            .order("id", desc=True)
            .execute()
            .data
        )
    except Exception:
        data = (
            sb.table("gouv_plans_action")
            .select("id, date_creation, filiere, indicateur_cible, action_libelle, responsable, statut")
            .eq("organisation_id", org_id)
            .order("id", desc=True)
            .execute()
            .data
        )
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
) -> None:
    sb = get_supabase()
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
    try:
        sb.table("gouv_plans_action").insert(payload_complet).execute()
    except Exception:
        payload_base = {
            k: v
            for k, v in payload_complet.items()
            if k not in ("budget_estime_ke", "gain_estime_ke")
        }
        sb.table("gouv_plans_action").insert(payload_base).execute()
