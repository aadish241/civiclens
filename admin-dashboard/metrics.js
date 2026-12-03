const DAY = 86400000;
const formatDate = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
});
function cityDay(value) {
  return new Date(Date.parse(value) + 330 * 60000).toISOString().slice(0, 10);
}
function summarize(reports) {
  const finished = reports.filter((r) => ['Closed', 'Resolved'].includes(r.status) && r.resolved_at);
  const eligible = finished.filter((r) => r.sla_deadline);
  const times = finished
    .map((r) => (Date.parse(r.resolved_at) - Date.parse(r.created_at)) / 3600000)
    .filter((h) => h >= 0);
  const onTime = eligible.filter((r) => Date.parse(r.resolved_at) <= Date.parse(r.sla_deadline)).length;
  return {
    count: reports.length,
    open: reports.filter((r) => !['Closed', 'Resolved'].includes(r.status)).length,
    resolved: finished.length,
    eligible: eligible.length,
    onTime,
    compliance: eligible.length ? Math.round((100 * onTime) / eligible.length) : null,
    hours: times.length ? times.reduce((a, b) => a + b, 0) / times.length : null,
  };
}
function dailySeries(reports, today, days) {
  const counts = new Map();
  for (let i = days - 1; i >= 0; i--) {
    const date = new Date(Date.parse(today) - i * DAY).toISOString().slice(0, 10);
    counts.set(date, 0);
  }
  for (const r of reports) {
    const day = cityDay(r.created_at);
    if (counts.has(day)) counts.set(day, counts.get(day) + 1);
  }
  return [...counts].map(([date, count]) => ({ date, count }));
}
export { formatDate, summarize, dailySeries };
