import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const number = new Intl.NumberFormat('fr-MA', { maximumFractionDigits: 0 });
const fmt = (value) => number.format(value);
const quarter = (value) => {
  const [year, part] = value.split('Q');
  return `T${part} ${year}`;
};
const methods = {
  dernier_parc: 'Dernier parc connu',
  tendance_4t: 'Tendance sur 4 trimestres',
  ridge: 'Régression Ridge',
};

function Chart({ series, forecast }) {
  const [span, setSpan] = useState(20);
  const [selected, setSelected] = useState(null);
  const observed = series.filter((point) => point.ftth !== null).slice(-span);
  const latest = observed.at(-1);
  const points = [...observed, { quarter: forecast.quarter, ftth: forecast.value, projected: true }];
  const active = points.find((p) => p.quarter === selected) ?? points.at(-1);
  const W = 960, H = 310, left = 72, right = 36, top = 28, bottom = 39;
  const max = 500000 * Math.ceil(Math.max(...points.flatMap((p) => [p.ftth, p.adsl ?? 0])) / 500000);
  const x = (i) => left + i * (W - left - right) / (points.length - 1);
  const y = (value) => H - bottom - value * (H - bottom - top) / max;
  const activeIndex = points.indexOf(active);
  const ticks = Array.from({ length: 5 }, (_, index) => max * index / 4);
  const line = (key) => observed.map((p, i) => `${x(i)},${y(p[key])}`).join(' ');

  return <section className="panel chart-panel">
    <div className="section-top">
      <div><h2>Évolution trimestrielle</h2><p>Parc national d’abonnements</p></div>
      <div className="segments" aria-label="Période affichée">
        {[[8, '2 ans'], [20, '5 ans'], [Infinity, 'Tout']].map(([key, label]) =>
          <button key={label} className={span === key ? 'chosen' : ''} aria-pressed={span === key}
            onClick={() => { setSpan(key); setSelected(null); }}>{label}</button>)}
      </div>
    </div>
    <div className="legend"><span><i className="ftth" /> Fibre FTTH</span><span><i className="adsl" /> ADSL</span><span><i className="future" /> Prévision FTTH</span></div>
    <div className="chart-readout" aria-live="polite">
      <strong>{quarter(active.quarter)}</strong>
      <span>{active.projected ? 'Prévision FTTH' : 'FTTH'} <b>{fmt(active.ftth)}</b></span>
      {active.adsl !== undefined && <span>ADSL <b>{fmt(active.adsl)}</b></span>}
    </div>
    <div className="plot"><svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label="Courbes FTTH et ADSL par trimestre">
      {ticks.map((tick) => <g key={tick}>
        <line className="grid" x1={left} x2={W-right} y1={y(tick)} y2={y(tick)} />
        <text x={left-12} y={y(tick)+5} textAnchor="end">{tick ? `${fmt(tick/1000)} k` : '0'}</text>
      </g>)}
      <line className="cursor" x1={x(activeIndex)} x2={x(activeIndex)} y1={top} y2={H-bottom} />
      <polyline className="series adsl-line" points={line('adsl')} />
      <polyline className="series ftth-line" points={line('ftth')} />
      <line className="forecast-line" x1={x(points.length-2)} x2={x(points.length-1)}
        y1={y(latest.ftth)} y2={y(forecast.value)} />
      {points.map((p,i) => (i % Math.ceil(points.length/6) === 0 || i === points.length-1) &&
        <text key={p.quarter} x={x(i)} y={H-10} textAnchor={i===points.length-1 ? 'end' : 'middle'}>{quarter(p.quarter)}</text>)}
      {points.map((p,i) => <circle key={p.quarter} cx={x(i)} cy={y(p.ftth)} r={p === active ? 6 : 3}
        tabIndex={0} className={p.projected ? 'pred-dot' : 'obs-dot'}
        onPointerEnter={() => setSelected(p.quarter)} onFocus={() => setSelected(p.quarter)}
        onClick={() => setSelected(p.quarter)} aria-label={`${quarter(p.quarter)}, FTTH ${fmt(p.ftth)}`}>
        <title>{quarter(p.quarter)} · {fmt(p.ftth)}</title>
      </circle>)}
    </svg></div>
  </section>;
}

function Dashboard({ data }) {
  const { latest, forecast, mae, counts, verified } = data;
  return <>
    <header className="masthead"><div className="shell bar">
      <div className="wordmark"><span aria-hidden="true"><i /><i /><i /></span> Fibre Maroc</div>
      <a href={data.source} target="_blank" rel="noreferrer">Données ANRT ↗</a>
    </div></header>
    <main className="shell">
      <div className="intro"><h1>La fibre au Maroc</h1><p>Abonnements FTTH et ADSL, avec une prévision du prochain trimestre.</p></div>
      <div className="cards">
        <section className="card"><span>Fibre FTTH</span><strong>{fmt(latest.ftth)}</strong><small>{quarter(latest.quarter)} · observé</small></section>
        <section className="card"><span>ADSL</span><strong>{fmt(latest.adsl)}</strong><small>{quarter(latest.quarter)} · observé</small></section>
        <section className="card forecast-card"><span>Prévision fibre</span><strong>{fmt(forecast.value)}</strong><small>{quarter(forecast.quarter)} · {methods[forecast.method]}</small></section>
      </div>
      <Chart series={data.series} forecast={forecast} />
      <section className="panel evaluation">
        <div className="section-top"><div><h2>Évaluation des prévisions</h2><p>Erreur absolue moyenne, en abonnements</p></div></div>
        <div className="table-wrap"><table>
          <thead><tr><th>Méthode</th><th>Validation · {counts.validation} trimestres</th><th>Test · {counts.test} trimestres</th></tr></thead>
          <tbody>{Object.entries(methods).map(([key, label]) =>
            <tr key={key}><th>{label}{key === forecast.method && <span className="pill">En service</span>}</th>
              <td>{fmt(mae.validation[key])}</td><td>{fmt(mae.test[key])}</td></tr>)}</tbody>
        </table></div>
        <p className="decision">{data.decision}</p>
        {verified.length > 0 && <p className="decision">Dernière prévision publiée évaluée · {quarter(verified.at(-1).quarter)} · erreur de {fmt(verified.at(-1).error)} abonnements.</p>}
      </section>
      <footer>Source · ANRT / data.gov.ma <span>Édition {forecast.release}{data.tracking ? ` · MLflow v${data.tracking.version}` : ''}</span></footer>
    </main>
  </>;
}

function App() {
  const [state, setState] = useState({ status: 'chargement' });
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/v1/observatoire', { signal: controller.signal })
      .then((response) => { if (!response.ok) throw new Error(String(response.status)); return response.json(); })
      .then((data) => setState({ status: 'prêt', data }))
      .catch((error) => { if (error.name !== 'AbortError') setState({ status: 'erreur' }); });
    return () => controller.abort();
  }, []);
  if (state.status === 'chargement') return <main className="shell standalone" role="status">Chargement de l’observatoire…</main>;
  if (state.status === 'erreur') return <main className="shell standalone" role="alert">Les données sont temporairement indisponibles. Actualisez la page pour réessayer.</main>;
  return <Dashboard data={state.data} />;
}

createRoot(document.getElementById('root')).render(<App />);
