import { useState, useEffect } from "react";
import { toast } from "sonner";
import { FileDown, Printer, Search } from "lucide-react";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";

const BACKEND = process.env.REACT_APP_BACKEND_URL;

export const AdminLabels = () => {
  const [files, setFiles] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");

  useEffect(() => {
    api.get("/admin/labels")
      .then(({ data }) => setFiles(data))
      .catch(() => toast.error("Failed to load labels"))
      .finally(() => setLoading(false));
  }, []);

  if (loading) {
    return (
      <div className="flex justify-center py-20">
        <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  const allLabels = files.find((f) => f.name === "ALL_LABELS.pdf");
  const allSingles = files.filter((f) => f.name !== "ALL_LABELS.pdf");
  const q = search.trim().toLowerCase();
  const singles = q ? allSingles.filter((f) => f.name.toLowerCase().includes(q)) : allSingles;

  return (
    <div className="max-w-3xl" data-testid="admin-labels-section">
      <div className="border border-[#DDD7CF] rounded-lg bg-white p-8 mb-8">
        <h2 className="font-display text-lg uppercase tracking-wide text-[#1A1A1A] mb-2">Print-Ready Vial Labels</h2>
        <p className="text-sm text-[#6E675F] mb-6">
          Each PDF is sized at exactly <strong>40mm × 20mm</strong> — send them straight to your label printer or print shop.
        </p>
        {allLabels && (
          <a
            href={`${BACKEND}${allLabels.url_path}?download=1`}
            download="ALL_LABELS.pdf"
            data-testid="download-all-labels-button"
            className="inline-flex items-center gap-2 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#75665A] transition-colors"
          >
            <Printer className="w-4 h-4" /> Download All Labels (one PDF, {allSingles.length} pages)
          </a>
        )}
      </div>

      {allSingles.length > 0 && (
        <div className="flex flex-col sm:flex-row sm:items-center gap-3 mb-4">
          <div className="relative flex-1 max-w-sm">
            <Search className="w-4 h-4 text-[#8C7B6B] absolute left-3 top-1/2 -translate-y-1/2" />
            <Input
              data-testid="admin-label-search-input"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search labels…"
              className="pl-9"
            />
          </div>
          <p className="text-sm text-[#6E675F]" data-testid="admin-labels-count">
            {singles.length} label{singles.length === 1 ? "" : "s"}
          </p>
        </div>
      )}

      {allSingles.length === 0 && (
        <p className="text-sm text-[#6E675F]" data-testid="admin-no-labels">No labels generated yet.</p>
      )}
      {allSingles.length > 0 && singles.length === 0 && (
        <p className="text-sm text-[#6E675F] py-6 text-center" data-testid="admin-no-labels-match">No labels match "{search.trim()}".</p>
      )}
      {singles.length > 0 && (
        <div className="border border-[#DDD7CF] rounded-lg bg-white divide-y divide-[#EFEBE6]" data-testid="admin-labels-list">
          {singles.map((f) => (
            <a
              key={f.name}
              href={`${BACKEND}${f.url_path}?download=1`}
              download={f.name}
              data-testid={`label-download-${f.name.replace(".pdf", "")}`}
              className="flex items-center justify-between px-6 py-3.5 hover:bg-[#F7F5F2] transition-colors group"
            >
              <span className="text-sm text-[#1A1A1A] font-medium truncate">{f.name}</span>
              <span className="flex items-center gap-2 text-xs text-[#8C7B6B] font-semibold uppercase tracking-[0.1em] shrink-0">
                <FileDown className="w-4 h-4" /> PDF
              </span>
            </a>
          ))}
        </div>
      )}
    </div>
  );
};
