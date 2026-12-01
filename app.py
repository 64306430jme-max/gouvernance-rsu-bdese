st.subheader("📋 Registre des Plans d'Action Correctifs (avec volet financier)")
        liste_f_act = [
            "Technique / Opérations",
            "Accueil / Animation / Services",
            "Administration / Support",
            "Soins / Médico-social",
            "Sécurité / Prévention",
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
