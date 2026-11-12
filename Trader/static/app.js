const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
const compactCurrency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 2 });
const priceFormat = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 8 });
const numberFormat = new Intl.NumberFormat('en-US', { maximumFractionDigits: 6 });

function safeText(value) {
  return String(value ?? '').replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[character]);
}

function signedMoney(value) {
  const amount = Number(value || 0);
  const sign = amount > 0 ? '+' : '';
  return `${sign}${currency.format(amount)}`;
}

function timeText(value) {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '--' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function renderChart(points) {
  if (!Array.isArray(points) || points.length < 2) return '<div class="empty-state">Waiting for finalized candle history</div>';
  const width = 400;
  const height = 108;
  const values = points.flatMap((point) => [Number(point.close), Number(point.ma), Number(point.threshold)]).filter(Number.isFinite);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const y = (value) => height - 8 - ((value - min) / range) * (height - 16);
  const x = (index) => 4 + (index / (points.length - 1)) * (width - 8);
  const path = (key) => points.map((point, index) => `${index ? 'L' : 'M'}${x(index).toFixed(1)},${y(Number(point[key])).toFixed(1)}`).join(' ');
  return `<svg class="market-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Closed-candle price, EMA and entry threshold">
    <path d="${path('threshold')}" fill="none" stroke="#d5a25c" stroke-width="1" stroke-dasharray="4 4"/>
    <path d="${path('ma')}" fill="none" stroke="#418b68" stroke-width="1.7"/>
    <path d="${path('close')}" fill="none" stroke="#253b32" stroke-width="1.8"/>
  </svg>`;
}

function renderMarket(market) {
  const status = market.status || 'waiting';
  const signal = market.signal || 'WAITING';
  const signalClass = signal === 'ENTRY' ? 'entry' : signal === 'EXIT' ? 'exit' : '';
  const price = market.price ?? market.close;
  const marketMeta = market.market_cap_rank
    ? `#${market.market_cap_rank} ${safeText(market.market_cap_name)} · ${compactCurrency.format(Number(market.market_cap_usd || 0))}`
    : market.position_open ? 'HELD / OUTSIDE CURRENT TOP 50' : 'Fallback / not currently ranked';
  return `<article class="market-card">
    <div class="market-card-head"><div><span class="market-name">${safeText(market.symbol)}</span><div class="market-meta">${marketMeta}</div></div><span class="market-state ${safeText(status)}"><i></i>${safeText(status.replace('_', ' '))}</span></div>
    <div class="market-price-row"><strong class="market-price">${price == null ? '--' : priceFormat.format(Number(price))}</strong><span class="signal-pill ${signalClass}">${safeText(signal.replace('_', ' '))}</span></div>
    <div class="chart-box">${renderChart(market.chart)}</div>
    <div class="market-stats">
      <div><span>Last closed</span><strong>${market.close == null ? '--' : priceFormat.format(Number(market.close))}</strong></div>
      <div><span>EMA</span><strong>${market.moving_average == null ? '--' : priceFormat.format(Number(market.moving_average))}</strong></div>
      <div><span>Entry level</span><strong>${market.buy_threshold == null ? '--' : priceFormat.format(Number(market.buy_threshold))}</strong></div>
    </div>
    <div class="market-foot"><span>${market.candle_timestamp ? new Date(market.candle_timestamp).toLocaleString() : 'No finalized candle'}</span><span>${market.candle_age_seconds == null ? '' : `${market.candle_age_seconds}s past close`}</span></div>
    ${market.error ? `<div class="market-foot negative">${safeText(market.error)}</div>` : ''}
  </article>`;
}

function renderUniverse(universe) {
  const summary = document.getElementById('universe-summary');
  summary.className = `universe-banner ${safeText(universe.status)}`;
  const refreshed = universe.refreshed_at ? `Updated ${new Date(universe.refreshed_at).toLocaleString()}` : 'No successful refresh yet';
  const errorSummary = universe.error ? ' · Refresh failed; retry scheduled' : '';
  summary.innerHTML = `<span>${safeText(universe.status.toUpperCase())} · ${universe.ranked_count}/${universe.top_n} ranked · ${universe.mapped_count} active Binance/${safeText(universe.quote_currency)} pairs monitored</span><span>${safeText(refreshed)}${errorSummary}</span>`;
  const coverage = universe.ranked_count
    ? `${universe.mapped_count} mapped / ${universe.unmatched_count} unavailable`
    : 'Ranking not loaded';
  document.getElementById('universe-count').textContent = coverage;
  const body = document.getElementById('universe-body');
  if (!universe.assets.length) {
    body.innerHTML = '<tr><td colspan="5" class="table-empty">Market-cap ranking has not loaded</td></tr>';
    return;
  }
  body.innerHTML = universe.assets.map((asset) => {
    const mapped = Boolean(asset.binance_symbol);
    const status = mapped ? 'Mapped' : asset.status === 'duplicate_symbol_unmapped' ? 'Duplicate ticker' : 'No active pair';
    return `<tr><td>${safeText(asset.rank)}</td><td>${safeText(asset.name)} <span class="muted">${safeText(asset.symbol)}</span></td><td>${asset.market_cap_usd == null ? '--' : compactCurrency.format(Number(asset.market_cap_usd))}</td><td>${mapped ? safeText(asset.binance_symbol) : '--'}</td><td class="coverage-status ${mapped ? 'mapped' : 'unmapped'}">${status}</td></tr>`;
  }).join('');
}

function renderPositions(positions) {
  const body = document.getElementById('positions-body');
  if (!positions.length) {
    body.innerHTML = '<tr><td colspan="5" class="table-empty">No open positions</td></tr>';
    return;
  }
  body.innerHTML = positions.map((position) => {
    const pnl = Number(position.unrealized_pnl || 0);
    return `<tr><td>${safeText(position.symbol)}</td><td>${numberFormat.format(position.quantity)}</td><td>${priceFormat.format(position.entry_price)}</td><td>${priceFormat.format(position.mark_price)}</td><td class="${pnl >= 0 ? 'positive' : 'negative'}">${signedMoney(pnl)}</td></tr>`;
  }).join('');
}

function renderFills(fills) {
  const body = document.getElementById('fills-body');
  if (!fills.length) {
    body.innerHTML = '<tr><td colspan="5" class="table-empty">No simulated fills</td></tr>';
    return;
  }
  body.innerHTML = fills.slice(0, 12).map((fill) => {
    const pnl = fill.realized_pnl == null ? null : Number(fill.realized_pnl);
    return `<tr><td>${timeText(fill.timestamp)}</td><td>${safeText(fill.symbol)}</td><td>${safeText(fill.side)}</td><td>${priceFormat.format(fill.price)}</td><td class="${pnl == null ? '' : pnl >= 0 ? 'positive' : 'negative'}">${pnl == null ? '--' : signedMoney(pnl)}</td></tr>`;
  }).join('');
}

function renderEvents(events) {
  const root = document.getElementById('events-list');
  document.getElementById('event-count').textContent = `${events.length} recent`;
  if (!events.length) {
    root.innerHTML = '<div class="table-empty">Waiting for events</div>';
    return;
  }
  root.innerHTML = events.slice(0, 30).map((event) => `<div class="event-row">
    <span class="event-time">${timeText(event.timestamp)}</span>
    <span class="event-type">${safeText(event.event_type)}</span>
    <span class="event-symbol">${safeText(event.symbol || 'SYSTEM')}</span>
    <span class="event-message">${safeText(event.message)}</span>
  </div>`).join('');
}

function renderState(state) {
  const connection = document.querySelector('.connection');
  const dot = document.getElementById('connection-dot');
  const label = document.getElementById('connection-label');
  connection.classList.toggle('online', state.status === 'online');
  connection.classList.toggle('error', state.status === 'degraded');
  label.textContent = state.status === 'online' ? 'Market data live' : state.status === 'degraded' ? 'Data issue' : state.status;
  dot.title = state.last_error || 'Public Binance data connection';
  document.getElementById('system-status').textContent = state.status.toUpperCase();
  document.getElementById('system-status').className = state.status === 'online' ? 'positive' : state.status === 'degraded' ? 'negative' : '';
  document.getElementById('updated-at').textContent = `Updated ${timeText(state.server_time)} UTC`;
  document.getElementById('equity-value').textContent = currency.format(state.account.equity);
  document.getElementById('cash-value').textContent = currency.format(state.account.cash);
  document.getElementById('exposure-value').textContent = currency.format(state.account.exposure);
  document.getElementById('realized-value').textContent = signedMoney(state.account.realized_pnl);
  document.getElementById('realized-value').className = Number(state.account.realized_pnl) >= 0 ? 'positive' : 'negative';
  document.getElementById('daily-pnl').textContent = `Daily P&L ${signedMoney(state.account.daily_pnl)}`;
  document.getElementById('daily-pnl').className = Number(state.account.daily_pnl) >= 0 ? 'positive' : 'negative';
  document.getElementById('positions-count').textContent = `${state.account.open_positions} open positions`;
  document.getElementById('strategy-rule').textContent = `${state.config.ma_type} ${state.config.ma_period} / ${(state.config.drop_pct * 100).toFixed(0)}% pullback / ${state.config.timeframe}`;
  document.getElementById('limits-note').textContent = `Paper caps: ${currency.format(state.config.max_gross_exposure_quote)} gross · ${state.config.max_open_positions} positions`;
  const pauseButton = document.getElementById('pause-button');
  pauseButton.disabled = false;
  pauseButton.textContent = state.paused ? 'Resume entries' : 'Pause entries';
  pauseButton.setAttribute('aria-pressed', String(state.paused));
  pauseButton.dataset.paused = String(state.paused);
  document.getElementById('markets').innerHTML = state.market.map(renderMarket).join('');
  renderUniverse(state.universe);
  renderPositions(state.positions);
  renderFills(state.fills);
  renderEvents(state.events);
}

async function refresh() {
  try {
    const response = await fetch('/api/state', { cache: 'no-store' });
    if (!response.ok) throw new Error(`Dashboard API returned ${response.status}`);
    renderState(await response.json());
  } catch (error) {
    document.getElementById('connection-label').textContent = 'Dashboard offline';
    document.querySelector('.connection').className = 'connection error';
    document.getElementById('system-status').textContent = 'UNAVAILABLE';
  }
}

document.getElementById('pause-button').addEventListener('click', async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const response = await fetch('/api/control/pause', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paused: button.dataset.paused !== 'true' }),
    });
    if (!response.ok) throw new Error('Could not update paper entry pause state.');
    await refresh();
  } catch (error) {
    button.textContent = 'Control error';
  } finally {
    button.disabled = false;
  }
});

refresh();
window.setInterval(refresh, 5000);