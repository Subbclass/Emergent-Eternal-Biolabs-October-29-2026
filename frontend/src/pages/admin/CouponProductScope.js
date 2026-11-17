import { useMemo, useState } from "react";
import { Input } from "../../components/ui/input";

// Per-coupon product toggles. All products are ON by default; switching one off adds it to excluded_product_ids.
export const CouponProductScope = ({ products, excluded, appliesToBundles, onChange }) => {
  const [q, setQ] = useState("");
  const excludedSet = useMemo(() => new Set(excluded), [excluded]);
  const list = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return [...products]
      .sort((a, b) => a.name.localeCompare(b.name) || String(a.dosage).localeCompare(String(b.dosage)))
      .filter((p) => !needle || `${p.name} ${p.dosage}`.toLowerCase().includes(needle));
  }, [products, q]);
  const onCount = products.length - excluded.length;

  const toggle = (id) => onChange({ excluded: excludedSet.has(id) ? excluded.filter((x) => x !== id) : [...excluded, id], appliesToBundles });
  const setAll = (on) => onChange({ excluded: on ? [] : products.map((p) => p.id), appliesToBundles });

  return (
    <div className="mt-4 border border-[#DDD7CF] rounded-lg bg-[#F7F5F2] p-4" data-testid="coupon-product-scope">
      <div className="flex items-center justify-between gap-3 flex-wrap mb-2">
        <div>
          <p className="text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B]">Applies to</p>
          <p className="text-xs text-[#6E675F] mt-0.5" data-testid="coupon-scope-summary">
            {excluded.length === 0 ? "All products" : `${onCount} of ${products.length} products`}{appliesToBundles ? " + bundles" : " · bundles off"} — switched-off items never earn this discount; new products are on automatically.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => setAll(true)} data-testid="coupon-scope-all-on" className="text-xs font-semibold text-[#8C7B6B] hover:text-[#1A1A1A]">All on</button>
          <span className="text-[#DDD7CF]">|</span>
          <button type="button" onClick={() => setAll(false)} data-testid="coupon-scope-all-off" className="text-xs font-semibold text-[#8C7B6B] hover:text-[#1A1A1A]">All off</button>
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a product…" data-testid="coupon-scope-search" className="h-8 w-44 bg-white" />
        </div>
      </div>
      <label className="flex items-center gap-2.5 py-1.5 cursor-pointer border-b border-[#DDD7CF] mb-1" data-testid="coupon-scope-bundles">
        <input type="checkbox" checked={appliesToBundles} onChange={(e) => onChange({ excluded, appliesToBundles: e.target.checked })} className="accent-[#8C7B6B] w-4 h-4" data-testid="coupon-scope-bundles-checkbox" />
        <span className="text-sm text-[#1A1A1A] font-medium">Bundles / stacks</span>
      </label>
      <div className="max-h-52 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 gap-x-6">
        {list.map((p) => {
          const on = !excludedSet.has(p.id);
          return (
            <label key={p.id} className="flex items-center gap-2.5 py-1 cursor-pointer" data-testid={`coupon-scope-product-${p.id}`}>
              <input type="checkbox" checked={on} onChange={() => toggle(p.id)} className="accent-[#8C7B6B] w-4 h-4" data-testid={`coupon-scope-toggle-${p.id}`} />
              <span className={`text-sm truncate ${on ? "text-[#1A1A1A]" : "text-[#9A9088] line-through"}`}>{p.name} {p.dosage}</span>
            </label>
          );
        })}
        {list.length === 0 && <p className="text-xs text-[#6E675F] py-2">No products match.</p>}
      </div>
    </div>
  );
};
