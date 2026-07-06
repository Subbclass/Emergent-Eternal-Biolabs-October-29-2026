const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const addressLines = (a) => {
  if (!a) return "<p class='muted'>No shipping address on file</p>";
  return `
    <p class="addr-name">${esc(a.name)}</p>
    <p>${esc(a.line1)}${a.line2 ? ", " + esc(a.line2) : ""}</p>
    <p class="addr-city">${esc(a.city)}, ${esc(a.province)}&nbsp;&nbsp;${esc(a.postal_code)}</p>
    <p>${esc(a.country || "Canada").toUpperCase()}</p>
    ${a.phone ? `<p class="muted">Tel: ${esc(a.phone)}</p>` : ""}`;
};

export function printShippingDocs(order, shipFrom) {
  const fromLines = (shipFrom || "Eternal Biolabs").split("\n").map((l) => `<p>${esc(l)}</p>`).join("");
  const itemRows = order.items
    .map((i, idx) => `<tr><td>${idx + 1}</td><td>${esc(i.name)}</td><td>${esc(i.dosage)}</td><td class="qty">${i.quantity}</td></tr>`)
    .join("");
  const totalUnits = order.items.reduce((s, i) => s + i.quantity, 0);
  const date = new Date(order.created_at).toLocaleDateString("en-CA");

  const html = `<!DOCTYPE html>
<html>
<head>
<title>${esc(order.order_number)} — Shipping Documents</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: Arial, Helvetica, sans-serif; color: #000; }
  .page { padding: 0.5in; page-break-after: always; }
  .page:last-child { page-break-after: auto; }
  .muted { color: #555; }

  .label-box { border: 3px solid #000; width: 6in; min-height: 4in; padding: 0.25in; display: flex; flex-direction: column; }
  .label-top { display: flex; justify-content: space-between; border-bottom: 2px solid #000; padding-bottom: 0.12in; }
  .from { font-size: 10pt; line-height: 1.4; }
  .from .hdr { font-size: 8pt; letter-spacing: 2px; font-weight: bold; }
  .order-ref { text-align: right; font-size: 10pt; }
  .order-ref .num { font-size: 14pt; font-weight: bold; }
  .ship-to { flex: 1; padding-top: 0.15in; }
  .ship-to .hdr { font-size: 9pt; letter-spacing: 3px; font-weight: bold; }
  .ship-to-addr { margin-top: 0.1in; font-size: 14pt; line-height: 1.5; }
  .addr-name { font-size: 17pt; font-weight: bold; }
  .addr-city { font-weight: bold; }
  .label-note { border-top: 2px solid #000; padding-top: 0.08in; font-size: 8pt; letter-spacing: 1px; }
  .cut-hint { margin-top: 0.2in; font-size: 8pt; color: #888; }

  .slip-header { display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 3px solid #000; padding-bottom: 0.15in; }
  .brand { font-size: 20pt; font-weight: bold; letter-spacing: 4px; }
  .doc-title { font-size: 11pt; letter-spacing: 3px; margin-top: 4px; }
  .slip-meta { text-align: right; font-size: 10pt; line-height: 1.6; }
  .slip-to { margin-top: 0.25in; font-size: 11pt; line-height: 1.5; }
  .slip-to .hdr { font-size: 9pt; letter-spacing: 2px; font-weight: bold; color: #555; }
  .slip-to .addr-name { font-size: 12pt; }
  table { width: 100%; border-collapse: collapse; margin-top: 0.3in; font-size: 10.5pt; }
  th { text-align: left; border-bottom: 2px solid #000; padding: 6px 8px; font-size: 9pt; letter-spacing: 1px; }
  td { border-bottom: 1px solid #ccc; padding: 7px 8px; }
  th.qty, td.qty { text-align: right; width: 60px; }
  tfoot td { border-bottom: none; border-top: 2px solid #000; font-weight: bold; }
  .slip-foot { margin-top: 0.4in; font-size: 9pt; color: #555; line-height: 1.6; }
</style>
</head>
<body>
  <div class="page">
    <div class="label-box">
      <div class="label-top">
        <div class="from"><p class="hdr">FROM</p>${fromLines}</div>
        <div class="order-ref"><p>ORDER</p><p class="num">${esc(order.order_number)}</p><p>${date}</p></div>
      </div>
      <div class="ship-to">
        <p class="hdr">SHIP TO</p>
        <div class="ship-to-addr">${addressLines(order.shipping_address)}</div>
      </div>
      <p class="label-note">${totalUnits} ITEM${totalUnits === 1 ? "" : "S"} · HANDLE WITH CARE · KEEP COOL</p>
    </div>
    <p class="cut-hint">Cut along the border and tape securely to the top of the box.</p>
  </div>

  <div class="page">
    <div class="slip-header">
      <div>
        <p class="brand">ETERNAL BIOLABS</p>
        <p class="doc-title">PACKING SLIP</p>
      </div>
      <div class="slip-meta">
        <p><strong>Order:</strong> ${esc(order.order_number)}</p>
        <p><strong>Date:</strong> ${date}</p>
        <p><strong>Customer:</strong> ${esc(order.customer_name || order.email)}</p>
      </div>
    </div>
    <div class="slip-to">
      <p class="hdr">SHIP TO</p>
      ${addressLines(order.shipping_address)}
    </div>
    <table>
      <thead><tr><th>#</th><th>ITEM</th><th>DOSAGE</th><th class="qty">QTY</th></tr></thead>
      <tbody>${itemRows}</tbody>
      <tfoot><tr><td></td><td colspan="2">TOTAL UNITS</td><td class="qty">${totalUnits}</td></tr></tfoot>
    </table>
    <div class="slip-foot">
      <p>Please verify the contents of this package against the list above.</p>
      <p>All products are for research purposes only. Store lyophilized peptides at 2–8°C.</p>
      <p>Questions? Reply to your order confirmation email.</p>
    </div>
  </div>
<script>window.addEventListener('load', function(){ setTimeout(function(){ window.print(); }, 300); });</script>
</body>
</html>`;

  const w = window.open("", "_blank", "width=900,height=1100");
  if (!w) return false;
  w.document.write(html);
  w.document.close();
  w.focus();
  return true;
}
