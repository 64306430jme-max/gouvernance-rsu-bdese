import duckdb
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from db_supabase import ajouter_plan_action, charger_donnees_socle, lister_plans_action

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
    row = df_ref[df_ref["code"] == code_ind].iloc[0]
    ecart = valeur - row["moyenne_strate"]

    if row["sens"] == "lower_better":
        if valeur <= row["seuil_vert"]:
            return '<span class="badge-vert">🟢 Conforme / Performant</span>', "#16a34a", ecart
        elif valeur <= row["seuil_orange"]:
            return '<span class="badge-orange">🟠 Vigilance strate</span>', "#d97706", ecart
        return '<span class="badge-rouge">🔴 Alerte gouvernance</span>', "#dc2626", ecart
    else:
        if valeur >= row["seuil_vert"]:
            return '<span class="badge-vert">🟢 Conforme / Performant</span>', "#16a34a", ecart
        elif valeur >= row["seuil_orange"]:
            return '<span class="badge-orange">🟠 Vigilance strate</span>', "#d97706", ecart
        return '<span class="badge-rouge">🔴 Alerte gouvernance</span>', "#dc2626", ecart


def consolider_etat_2026(con: duckdb.DuckDBPyConnection) -> dict:
    res = con.execute(
        """
        SELECT
            SUM(CASE WHEN mois = 11 THEN etp ELSE 0 END) AS etp_actuel,
            SUM(budget_vote_ke) AS budget_vote_annuel_ke,
            SUM(depense_012_ke) AS atterrissage_012_ke,
            SUM(CASE WHEN mois <= 11 THEN depense_012_ke ELSE 0 END) AS realise_11m_ke,
            SUM(absenteisme_pct * etp) / SUM(etp) AS absenteisme_pondere_pct
        FROM infra_2026
        """
    ).fetchone()

    etp, budget_vote, atterrissage_012, realise_11m, abs_2026 = res
    derapage_pct = ((atterrissage_012 - budget_vote) / budget_vote) * 100.0

    return {
        "annee": 2026,
        "statut": "État à date + Atterrissage",
        "etp": round(etp, 1),
        "budget_vote_ke": round(budget_vote, 1),
        "realise_11m_ke": round(realise_11m, 1),
        "chapitre_012_ke": round(atterrissage_012, 1),
        "derapage_012_pct": round(derapage_pct, 2),
        "absenteisme_pct": round(abs_2026, 2),
        "oeuvres_soc_eur": 605.0,
        "formation_pct": 0.90,
        "delai_recrut_j": 107.0,
        "turnover_pct": 9.3,
        "score_rse": 59.0,
        "score_marque_emp": 52.0,
    }


def projeter_2027_2031(
    etat_2026: dict,
    gvt_annuel_pct: float,
    rifseep_annuel_pct: float,
    taux_remplacement_pct: float,
    cible_oeuvres_soc_eur: float,
    cible_formation_pct: float,
    budget_rse_qvct_ke: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    annees = [2027, 2028, 2029, 2030, 2031]
    taux_depart_retraite = 0.042

    rows_fil_eau, rows_arbitre = [], []

    fe_etp = etat_2026["etp"]
    fe_ms = etat_2026["chapitre_012_ke"]
    fe_abs = etat_2026["absenteisme_pct"]
    fe_marque = etat_2026["score_marque_emp"]
    fe_rse = etat_2026["score_rse"]

    ar_etp = etat_2026["etp"]
    ar_ms_base = etat_2026["chapitre_012_ke"]
    ar_abs = etat_2026["absenteisme_pct"]

    for idx, an in enumerate(annees, start=1):
        progress = idx / 5.0

        # 1. Fil de l'eau
        fe_abs = min(13.0, fe_abs + 0.22)
        fe_ms = fe_ms * (1 + gvt_annuel_pct / 100.0) + (fe_ms * 0.0025)
        fe_marque = max(40.0, fe_marque - 1.2)
        fe_rse = min(70.0, fe_rse + 1.0)

        rows_fil_eau.append(
            {
                "annee": an,
                "statut": "Fil de l'eau",
                "etp": round(fe_etp, 1),
                "chapitre_012_ke": round(fe_ms, 1),
                "absenteisme_pct": round(fe_abs, 2),
                "oeuvres_soc_eur": etat_2026["oeuvres_soc_eur"],
                "formation_pct": etat_2026["formation_pct"],
                "delai_recrut_j": round(etat_2026["delai_recrut_j"] + idx * 2.5, 1),
                "turnover_pct": round(etat_2026["turnover_pct"] + idx * 0.2, 2),
                "score_rse": round(fe_rse, 1),
                "score_marque_emp": round(fe_marque, 1),
                "economie_couts_caches_ke": 0.0,
            }
        )

        # 2. Scénario arbitré
        departs = ar_etp * taux_depart_retraite
        recrutements = departs * (taux_remplacement_pct / 100.0)
        ratio_etp = (ar_etp - departs + recrutements) / ar_etp
        ar_etp = ar_etp * ratio_etp

        oeuvres_an = etat_2026["oeuvres_soc_eur"] + (cible_oeuvres_soc_eur - etat_2026["oeuvres_soc_eur"]) * progress
        form_an = etat_2026["formation_pct"] + (cible_formation_pct - etat_2026["formation_pct"]) * progress

        delta_oeuvres_ke = ((oeuvres_an - etat_2026["oeuvres_soc_eur"]) * ar_etp) / 1000.0
        delta_form_ke = ar_ms_base * ((form_an - etat_2026["formation_pct"]) / 100.0)

        levier_form = (form_an - 1.0) * 0.35
        levier_social = (oeuvres_an - 600.0) / 500.0
        levier_qvct = (budget_rse_qvct_ke - 25.0) / 60.0
        surcharge_non_rempl = max(0.0, (95.0 - taux_remplacement_pct) * 0.045)

        inflexion_abs = -(0.28 * levier_form + 0.25 * levier_social + 0.32 * levier_qvct) + surcharge_non_rempl + 0.08
        ar_abs = float(np.clip(ar_abs + inflexion_abs, 6.5, 14.5))

        pts_abs_evites = fe_abs - ar_abs
        economie_abs_ke = ar_ms_base * (pts_abs_evites * 0.0135)

        taux_evol_unitaire = (gvt_annuel_pct + rifseep_annuel_pct) / 100.0
        ar_ms_base = ar_ms_base * ratio_etp * (1.0 + taux_evol_unitaire)
        ms_nette_totale = ar_ms_base + delta_oeuvres_ke + delta_form_ke + budget_rse_qvct_ke - economie_abs_ke

        score_rse_an = float(np.clip(etat_2026["score_rse"] + idx * (1.1 + budget_rse_qvct_ke / 28.0), 30.0, 96.0))
        score_marque_an = float(
            np.clip(
                etat_2026["score_marque_emp"]
                + idx
                * (rifseep_annuel_pct * 1.6 + levier_social * 2.8 + levier_form * 2.0 - surcharge_non_rempl * 2.5),
                25.0,
                95.0,
            )
        )
        ar_delai = float(np.clip(107.0 - (score_marque_an - 52.0) * 1.15, 45.0, 140.0))
        ar_turnover = float(np.clip(9.3 - (score_marque_an - 52.0) * 0.09, 4.5, 14.0))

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


# ==============================================================================
# 3. CHARGEMENT SUPABASE + PONT ANALYTIQUE DUCKDB
# ==============================================================================
ORG_ID = "demo_val_d_ille"
df_ref, df_hist_raw, infra_2026 = charger_donnees_socle(ORG_ID)

con = duckdb.connect(database=":memory:")
con.register("infra_2026", infra_2026)
df_hist = df_hist_raw.drop(columns=["id", "organisation_id"], errors="ignore")


# ==============================================================================
# 4. BARRE LATÉRALE : NAVIGATION & SIMULATEUR
# ==============================================================================
with st.sidebar:
    st.markdown("### 🏛️ Commune de Val-d'Ille")
    st.caption("Strate DGCL : 100 à 349 agents • Exercice : **Nov. 2026**")
    st.divider()

    mode_vue = st.radio(
        "Mode de lecture de la plateforme",
        options=[
            "🧭 Gouvernance Stratégique (Élus / DGS)",
            "⚙️ Pilotage Opérationnel (DRH / Services)",
        ],
        index=0,
    )

    st.divider()
    st.markdown("### 🎛️ Simulateur 2027 – 2031")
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
    oeuvres_cible = st.slider("Action sociale & PSC cible 2031 (€/agent)", 450, 1200, def_oeuvres, 10)
    form_cible = st.slider("Plan de formation cible (% Masse Sal.)", 0.50, 2.20, def_form, 0.05)
    budget_rse_ke = st.slider("Budget annuel Prévention QVCT & RSE (k€/an)", 0, 150, def_rse, 5)


etat_2026 = consolider_etat_2026(con)
df_fil_eau, df_arbitre = projeter_2027_2031(
    etat_2026, gvt_pct, rifseep_pct, rempl_pct, oeuvres_cible, form_cible, budget_rse_ke
)
df_passe_present = pd.concat(
    [df_hist, pd.DataFrame([{k: etat_2026[k] for k in df_hist.columns}])],
    ignore_index=True,
)


# ==============================================================================
# 5. RENDU DES DEUX VUES
# ==============================================================================
if "Gouvernance" in mode_vue:
    st.title("🧭 Cockpit de Gouvernance Stratégique (2021 – 2031)")
    st.markdown(
        "**Vision unifiée sur 11 ans :** Rétrospective RSU (2021-2025) • Photographie & Atterrissage 2026 • "
        "Projections budgétaires, sociales et RSE à horizon 2031 comparées aux moyennes de la strate DGCL."
    )

    st.subheader("1. État de santé à date (Atterrissage 2026 vs Moyennes de Strate)")
    c1, c2, c3, c4 = st.columns(4)

    with c1:
        badge, _, _ = evaluer_feu("derapage_012", etat_2026["derapage_012_pct"], df_ref)
        st.markdown(
            f"""<div class="kpi-card">
                <div class="kpi-title">Atterrissage Chapitre 012 (2026)</div>
                <div class="kpi-value">{etat_2026['chapitre_012_ke']:,.0f} k€</div>
                <div class="kpi-sub">Écart vs Budget voté : <b>+{etat_2026['derapage_012_pct']}%</b> ({etat_2026['etp']} ETP)<br>{badge}</div>
            </div>""".replace(",", " "),
            unsafe_allow_html=True,
        )

    with c2:
        badge, _, ecart = evaluer_feu("absenteisme", etat_2026["absenteisme_pct"], df_ref)
        st.markdown(
            f"""<div class="kpi-card">
                <div class="kpi-title">Taux d'absentéisme 2026</div>
                <div class="kpi-value">{etat_2026['absenteisme_pct']} %</div>
                <div class="kpi-sub">Moyenne strate DGCL : <b>9.2 %</b> ({ecart:+.1f} pt)<br>{badge}</div>
            </div>""",
            unsafe_allow_html=True,
        )

    with c3:
        badge, _, _ = evaluer_feu("marque_emp", etat_2026["score_marque_emp"], df_ref)
        st.markdown(
            f"""<div class="kpi-card">
                <div class="kpi-title">Indice Marque Employeur</div>
                <div class="kpi-value">{etat_2026['score_marque_emp']:.0f} / 100</div>
                <div class="kpi-sub">Délai recrutement : <b>{etat_2026['delai_recrut_j']:.0f} j</b> (Strate : 82 j)<br>{badge}</div>
            </div>""",
            unsafe_allow_html=True,
        )

    with c4:
        badge, _, ecart = evaluer_feu("score_rse", etat_2026["score_rse"], df_ref)
        st.markdown(
            f"""<div class="kpi-card">
                <div class="kpi-title">Score RSE & Transition</div>
                <div class="kpi-value">{etat_2026['score_rse']:.0f} / 100</div>
                <div class="kpi-sub">Moyenne strate : <b>56 / 100</b> ({ecart:+.0f} pts)<br>{badge}</div>
            </div>""",
            unsafe_allow_html=True,
        )

    st.subheader("2. Trajectoires comparées sur 11 ans (Rétrospective, État 2026 & Arbitrages 2031)")
    col_g1, col_g2 = st.columns(2)
    df_plot_fe = pd.concat([df_passe_present.tail(1), df_fil_eau], ignore_index=True)
    df_plot_ar = pd.concat([df_passe_present.tail(1), df_arbitre], ignore_index=True)

    with col_g1:
        fig_ms = go.Figure()
        fig_ms.add_trace(
            go.Scatter(
                x=df_passe_present["annee"],
                y=df_passe_present["chapitre_012_ke"],
                mode="lines+markers",
                name="Réalisé RSU & Atterrissage 2026",
                line=dict(color="#1e293b", width=3),
            )
        )
        fig_ms.add_trace(
            go.Scatter(
                x=df_plot_fe["annee"],
                y=df_plot_fe["chapitre_012_ke"],
                mode="lines+markers",
                name="Projection Fil de l'eau",
                line=dict(color="#94a3b8", width=2.5, dash="dash"),
            )
        )
        fig_ms.add_trace(
            go.Scatter(
                x=df_plot_ar["annee"],
                y=df_plot_ar["chapitre_012_ke"],
                mode="lines+markers",
                name="Scénario Arbitré (coût net)",
                line=dict(color="#2563eb", width=3.5),
            )
        )
        fig_ms.add_vline(x=2026, line_dash="dot", line_color="#dc2626")
        fig_ms.update_layout(
            title=dict(text="Masse Salariale Nette — Chapitre 012 (k€)", y=0.97, x=0.0, xanchor="left"),
            xaxis_title="Exercice (ligne rouge pointillée = État 2026)",
            yaxis_title="k€",
            height=420,
            legend=dict(
                orientation="h",
                yanchor="top",
                y=-0.22,
                xanchor="left",
                x=0,
            ),
            margin=dict(l=20, r=20, t=55, b=95),
        )
        st.plotly_chart(fig_ms, use_container_width=True)

    with col_g2:
        fig_abs = go.Figure()
        fig_abs.add_trace(
            go.Scatter(
                x=df_passe_present["annee"],
                y=df_passe_present["absenteisme_pct"],
                mode="lines+markers",
                name="Historique & 2026",
                line=dict(color="#1e293b", width=3),
            )
        )
        fig_abs.add_trace(
            go.Scatter(
                x=df_plot_fe["annee"],
                y=df_plot_fe["absenteisme_pct"],
                mode="lines+markers",
                name="Fil de l'eau (usure pro.)",
                line=dict(color="#ef4444", width=2.5, dash="dash"),
            )
        )
        fig_abs.add_trace(
            go.Scatter(
                x=df_plot_ar["annee"],
                y=df_plot_ar["absenteisme_pct"],
                mode="lines+markers",
                name="Scénario Arbitré",
                line=dict(color="#10b981", width=3.5),
            )
        )
        fig_abs.add_trace(
            go.Scatter(
                x=list(range(2021, 2032)),
                y=[9.2] * 11,
                mode="lines",
                name="Moyenne Strate DGCL (9,2 %)",
                line=dict(color="#f59e0b", width=2, dash="dot"),
            )
        )
        fig_abs.add_vline(x=2026, line_dash="dot", line_color="#dc2626")
        fig_abs.update_layout(
            title=dict(text="Taux d'Absentéisme (%) vs Strate DGCL", y=0.97, x=0.0, xanchor="left"),
            xaxis_title="Exercice (ligne rouge pointillée = État 2026)",
            yaxis_title="%",
            height=420,
            legend=dict(
                orientation="h",
                yanchor="top",
                y=-0.22,
                xanchor="left",
                x=0,
            ),
            margin=dict(l=20, r=20, t=55, b=95),
        )
        st.plotly_chart(fig_abs, use_container_width=True)

    st.subheader("3. Bilan d'arbitrage à horizon 2031 (Aide au Débat d'Orientation Budgétaire)")
    cible_2031_ar = df_arbitre.iloc[-1]
    cumul_economies_caches = df_arbitre["economie_couts_caches_ke"].sum()
    ecart_cumule_ms = df_arbitre["chapitre_012_ke"].sum() - df_fil_eau["chapitre_012_ke"].sum()

    b1, b2, b3 = st.columns([1.2, 1.2, 1.6])
    with b1:
        st.metric(
            "Écart cumulé Chap. 012 sur 5 ans (vs Fil de l'eau)",
            f"{ecart_cumule_ms:+,.0f} k€".replace(",", " "),
            delta=f"{cible_2031_ar['etp']} ETP en 2031",
            delta_color="off",
        )
        st.metric(
            "Coûts cachés d'absentéisme évités (cumul 5 ans)",
            f"{cumul_economies_caches:+,.0f} k€".replace(",", " "),
        )
    with b2:
        st.metric(
            "Indice Marque Employeur projeté en 2031",
            f"{cible_2031_ar['score_marque_emp']:.0f} / 100",
            delta=f"{cible_2031_ar['score_marque_emp'] - etat_2026['score_marque_emp']:+.0f} pts vs 2026",
        )
        st.metric(
            "Indice RSE & Transition écologique en 2031",
            f"{cible_2031_ar['score_rse']:.0f} / 100",
            delta=f"{cible_2031_ar['score_rse'] - etat_2026['score_rse']:+.0f} pts vs 2026",
        )
    with b3:
        st.info(
            f"**Synthèse DOB automatique :**\n\n"
            f"Le scénario arbitré porte l'action sociale/PSC à **{oeuvres_cible} €/agent** et la formation à **{form_cible} %** d'ici 2031. "
            f"Il génère **{cumul_economies_caches:,.0f} k€ de coûts cachés évités** sur le mandat et ramène l'absentéisme à **{cible_2031_ar['absenteisme_pct']} %** en 2031.".replace(
                ",", " "
            )
        )

else:
    st.title("⚙️ Atelier de Pilotage Opérationnel — Exercice 2026")
    liste_filieres = ["Toutes les filières"] + [
        r[0] for r in con.execute("SELECT DISTINCT filiere FROM infra_2026 ORDER BY filiere").fetchall()
    ]
    filiere_sel = st.selectbox("Filtrer le périmètre opérationnel :", liste_filieres)
    clause_where = "" if filiere_sel == "Toutes les filières" else f"WHERE filiere = '{filiere_sel}'"

    kpis_op = con.execute(
        f"""
        SELECT
            SUM(CASE WHEN mois <= 11 THEN depense_012_ke ELSE 0 END),
            SUM(depense_012_ke),
            SUM(budget_vote_ke),
            SUM(CASE WHEN mois = 11 THEN postes_vacants_90j ELSE 0 END),
            SUM(CASE WHEN mois = 11 THEN fins_cdd_30j ELSE 0 END),
            SUM(CASE WHEN mois <= 11 THEN heures_sup ELSE 0 END)
        FROM infra_2026
        {clause_where}
        """
    ).fetchone()

    real_11m, att_12m, bud_12m, nb_vacants, nb_cdd, cumul_hsup = kpis_op
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Consommé Paie (11 mois)", f"{real_11m:,.0f} k€".replace(",", " "), f"{(real_11m/bud_12m)*100:.1f} % du voté", delta_color="off")
    k2.metric("Atterrissage Déc. vs Voté", f"{att_12m:,.0f} k€".replace(",", " "), f"{att_12m - bud_12m:+,.1f} k€".replace(",", " "), delta_color="inverse")
    k3.metric("Postes vacants > 90 j", f"{int(nb_vacants)} postes", f"{int(nb_cdd)} fins CDD sous 30 j", delta_color="inverse" if nb_vacants > 4 else "off")
    k4.metric("Heures sup. (Cumul 11m)", f"{int(cumul_hsup):,} h".replace(",", " "))

    col_op1, col_op2 = st.columns(2)
    with col_op1:
        df_mensuel = con.execute(
            f"""
            SELECT mois, SUM(budget_vote_ke) AS budget_m, SUM(depense_012_ke) AS depense_m
            FROM infra_2026 {clause_where} GROUP BY mois ORDER BY mois
            """
        ).df()
        mois_noms = ["Jan", "Fév", "Mar", "Avr", "Mai", "Juin", "Juil", "Août", "Sep", "Oct", "Nov", "Déc*"]
        fig_exec = go.Figure()
        fig_exec.add_trace(go.Scatter(x=mois_noms, y=df_mensuel["budget_m"].cumsum(), mode="lines", name="Budget Primitif M57", line=dict(color="#94a3b8", dash="dash")))
        fig_exec.add_trace(go.Scatter(x=mois_noms, y=df_mensuel["depense_m"].cumsum(), mode="lines+markers", name="Exécution DSN + Atterrissage", line=dict(color="#0f766e", width=3)))
        fig_exec.update_layout(title="Exécution cumulée du Chapitre 012 (k€)", height=350, margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_exec, use_container_width=True)

    with col_op2:
        df_par_filiere = con.execute(
            """
            SELECT filiere, ROUND(AVG(absenteisme_pct), 2) AS abs_moyen,
                   ROUND((SUM(depense_012_ke) - SUM(budget_vote_ke)) / SUM(budget_vote_ke) * 100, 2) AS derive_pct
            FROM infra_2026 GROUP BY filiere ORDER BY abs_moyen DESC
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

    st.subheader("📋 Registre des Plans d'Action Correctifs (Persisté sur Supabase)")
    col_tab, col_form = st.columns([1.8, 1.2])
    with col_form:
        with st.form("ajout_action_form", clear_on_submit=True):
            st.markdown("**➕ Nouvelle action opérationnelle**")
            f_cible = st.selectbox("Filière concernée", liste_filieres[1:])
            ind_cible = st.selectbox("Indicateur ciblé", ["Absentéisme / AT", "Attractivité recrutement", "Dépassement Heures Sup", "Formation obligatoire", "Mobilité RSE"])
            libelle_act = st.text_input("Description de l'action")
            resp_act = st.text_input("Pilote", value="DRH / Chef de service")
            statut_act = st.selectbox("Statut", ["En cours", "À arbitrer DOB", "Validé CST"])
            if st.form_submit_button("Enregistrer sur Supabase") and libelle_act.strip():
                ajouter_plan_action(f_cible, ind_cible, libelle_act.strip(), resp_act, statut_act, ORG_ID)
                st.cache_data.clear()
                st.success("Action sauvegardée !")
                st.rerun()

    with col_tab:
        st.dataframe(lister_plans_action(ORG_ID), use_container_width=True, hide_index=True)
