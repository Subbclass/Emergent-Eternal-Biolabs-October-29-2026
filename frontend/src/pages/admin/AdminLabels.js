import { useState, useEffect } from "react";
import { toast } from "sonner";
import { FileDown, Printer } from "lucide-react";
import api from "../../lib/api";

const BACKEND = process.env.REACT_APP_BACKEND_URL;

export const AdminLabels = () => {
  const [files, setFiles] = useState([]);
  const [loading, setLoading] = useState(true);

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
  const singles = files.filter((f) => f.name !== "ALL_LABELS.pdf");

  return (
    <div className="max-w-3xl" data-testid="admin-labels-section">
      <div className="border border-[#DDD7CF] rounded-lg bg-white p-8 mb-8">
        <h2 className="font-display text-lg uppercase tracking-wide text-[#1A1A1A] mb-2">Print-Ready Vial Labels</h2>
        <p className="text-sm text-[#6E675F] mb-6">
          Each PDF is sized at exactly <strong>40mm × 20mm</strong> — send them straight to your label printer or print shop.
        </p>
        {allLabels && (
          <a
            href={`${BACKEND}${allLabels.url_path}`}
            target="_blank"
            rel="noreferrer"
            data-testid="download-all-labels-button"
            className="inline-flex items-center gap-2 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#75665A] transition-colors"
          >
            <Printer className="w-4 h-4" /> Download All Labels (one PDF, {singles.length} pages)
          </a>
        )}
      </div>

      {singles.length === 0 ? (
        <p className="text-sm text-[#6E675F]" data-testid="admin-no-labels">No labels generated yet.</p>
      ) : (
        <div className="border border-[#DDD7CF] rounded-lg bg-white divide-y divide-[#EFEBE6]" data-testid="admin-labels-list">
          {singles.map((f) => (
            <a
              key={f.name}
              href={`${BACKEND}${f.url_path}`}
              target="_blank"
              rel="noreferrer"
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
