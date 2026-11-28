// BureauCat Public Insights dashboard logic

function createRow(serviceText, cityText, countText) {
  const tr = document.createElement('tr');
  const tdService = document.createElement('td');
  tdService.textContent = serviceText != null ? String(serviceText) : '-';
  const tdCity = document.createElement('td');
  tdCity.textContent = cityText != null ? String(cityText) : '-';
  const tdCount = document.createElement('td');
  tdCount.textContent = countText != null ? String(countText) : '0';

  tr.appendChild(tdService);
  tr.appendChild(tdCity);
  tr.appendChild(tdCount);
  return tr;
}

function renderEmptyRow(tbody, message) {
  tbody.replaceChildren();
  const tr = document.createElement('tr');
  const td = document.createElement('td');
  td.colSpan = 3;
  td.style.textAlign = 'center';
  td.textContent = message;
  tr.appendChild(td);
  tbody.appendChild(tr);
}

function renderMedianTime(el, data) {
  if (!el) return;
  if (data.median_answer_time_s != null) {
    el.textContent = `${Number(data.median_answer_time_s).toFixed(2)} s`;
  } else if (data.median_answer_time_ms != null) {
    el.textContent = `${(Number(data.median_answer_time_ms) / 1000).toFixed(2)} s`;
  } else {
    el.textContent = 'N/A';
  }
}

function renderServiceCity(tbody, data) {
  if (!tbody) return;
  tbody.replaceChildren();

  const rows = [];
  if (Array.isArray(data.questions_per_service_city)) {
    for (const item of data.questions_per_service_city) {
      if (!item) continue;
      rows.push(createRow(item.service, item.city, item.count));
    }
  } else {
    if (data.questions_per_service && typeof data.questions_per_service === 'object') {
      for (const [service, count] of Object.entries(data.questions_per_service)) {
        rows.push(createRow(service, 'All', count));
      }
    }
    if (data.questions_per_city && typeof data.questions_per_city === 'object') {
      for (const [city, count] of Object.entries(data.questions_per_city)) {
        rows.push(createRow('All', city, count));
      }
    }
  }

  if (rows.length === 0) {
    renderEmptyRow(tbody, 'No data');
  } else {
    for (const tr of rows) {
      tbody.appendChild(tr);
    }
  }
}

function renderMissingDocs(tbody, data) {
  if (!tbody) return;
  tbody.replaceChildren();

  const rows = [];
  if (Array.isArray(data.top_missing_documents)) {
    for (const item of data.top_missing_documents) {
      if (!item) continue;
      const service = item.service || item.doc || item.document || '-';
      const city = item.city || '-';
      const count = item.count ?? 0;
      rows.push(createRow(service, city, count));
    }
  } else if (data.top_missing_documents && typeof data.top_missing_documents === 'object') {
    for (const [doc, count] of Object.entries(data.top_missing_documents)) {
      rows.push(createRow(doc, '-', count));
    }
  }

  if (rows.length === 0) {
    renderEmptyRow(tbody, 'No missing documents');
  } else {
    for (const tr of rows) {
      tbody.appendChild(tr);
    }
  }
}

async function fetchInsights() {
  const medianEl = document.getElementById('median-time');
  const tbodySc = document.getElementById('service-city-tbody');
  const tbodyMd = document.getElementById('missing-docs-tbody');

  try {
    const res = await fetch('/api/insights');
    if (!res.ok) {
      throw new Error(`Failed to fetch insights: ${res.status}`);
    }
    const data = await res.json();
    renderMedianTime(medianEl, data);
    renderServiceCity(tbodySc, data);
    renderMissingDocs(tbodyMd, data);
  } catch (err) {
    if (medianEl && (medianEl.textContent === '--' || medianEl.textContent === '')) {
      medianEl.textContent = 'Unavailable';
    }
    if (tbodySc && tbodySc.children.length === 0) {
      renderEmptyRow(tbodySc, 'Unable to load insights data');
    }
    if (tbodyMd && tbodyMd.children.length === 0) {
      renderEmptyRow(tbodyMd, 'Unable to load missing documents data');
    }
    console.error('Insights error:', err);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => {
    fetchInsights();
    setInterval(fetchInsights, 5000);
  });
} else {
  fetchInsights();
  setInterval(fetchInsights, 5000);
}

window.fetchInsights = fetchInsights;
