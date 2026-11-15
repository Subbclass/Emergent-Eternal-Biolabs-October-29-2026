import { FileText, Link2, Calendar } from "lucide-react";

export const formatCoaDate = (iso) => {
  if (!iso) return "";
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-CA", { year: "numeric", month: "short", day: "numeric" });
};

export const NewestTag = ({ testid }) => (
  <span className="inline-flex items-center text-[9px] tracking-[0.14em] uppercase font-bold bg-[#2D6A4F] text-white px-1.5 py-0.5 rounded-none" data-testid={testid}>
    Newest
  </span>
);

// Every certificate ever published for a product, newest first; the selected one is what the viewer/card shows.
export const CoaArchiveList = ({ archive, selectedId, onSelect, productId, compact = false }) => {
  if (!archive?.length) return null;
  return (
    <div data-testid={`coa-archive-${productId}`}>
      <p className="text-[10px] tracking-[0.2em] uppercase font-semibold text-[#8C7B6B] mb-2 flex items-center gap-1.5">
        <Calendar className="w-3 h-3" /> CoA Archive · {archive.length}
      </p>
      <ul className={`flex flex-col ${compact ? "gap-1" : "gap-1.5"}`}>
        {archive.map((rec) => {
          const active = rec.id === selectedId;
          const Icon = rec.source === "link" ? Link2 : FileText;
          return (
            <li key={rec.id}>
              <button
                type="button"
                onClick={() => onSelect(rec)}
                aria-pressed={active}
                data-testid={`coa-archive-item-${rec.id}`}
                className={`w-full flex items-center gap-2 text-left border px-3 ${compact ? "py-1.5" : "py-2.5"} rounded-none transition-colors duration-200 ${
                  active ? "border-[#1A1A1A] bg-[#1A1A1A] text-[#F7F5F2]" : "border-[#DDD7CF] bg-white text-[#1A1A1A] hover:border-[#8C7B6B]"
                }`}
              >
                <Icon className={`w-3.5 h-3.5 shrink-0 ${active ? "text-[#F7F5F2]" : "text-[#8C7B6B]"}`} />
                <span className="text-xs font-semibold tabular-nums">{formatCoaDate(rec.test_date)}</span>
                {rec.lot_number && <span className={`text-[11px] truncate ${active ? "text-[#F7F5F2]/70" : "text-[#6E675F]"}`}>Lot {rec.lot_number}</span>}
                <span className="ml-auto flex items-center gap-1.5">
                  {rec.purity && <span className={`text-[11px] ${active ? "text-[#F7F5F2]/80" : "text-[#6E675F]"}`}>{rec.purity}</span>}
                  {rec.newest && <NewestTag testid={`coa-newest-tag-${rec.id}`} />}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
};
