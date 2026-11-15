import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import { FlaskConical, FileText, ArrowRight, History } from "lucide-react";
import api from "../lib/api";
import { Seo } from "../components/Seo";
import { SafeImage } from "../components/SafeImage";
import { CoaArchiveList, NewestTag, formatCoaDate } from "../components/CoaArchiveList";

function DetailRow({ label, value, testid }) {
  if (!value) return null;
  return (
    <div className="flex justify-between gap-3 py-1.5 border-b border-[#EFEBE6] last:border-0">
      <span className="text-[10px] tracking-[0.12em] uppercase text-[#6E675F]">{label}</span>
      <span className="text-xs font-semibold text-[#1A1A1A] text-right" data-testid={testid}>{value}</span>
    </div>
  );
}

// The card shows whichever archived certificate is selected (newest by default); product fields are the fallback.
export const selectedCoa = (r, selectedId) => r.archive?.find((a) => a.id === selectedId) || r.archive?.[0] || null;

function LabResultCard({ r }) {
  const [selectedId, setSelectedId] = useState(null);
  const current = selectedCoa(r, selectedId);
  const url = current?.url || r.lab_result_url;
  return (
    <div className="border border-[#DDD7CF] rounded-lg bg-white p-6 flex flex-col" data-testid={`lab-result-card-${r.id}`}>
      <div className="flex items-center gap-4 mb-4">
        <SafeImage src={r.image_url} alt={r.name} className="w-16 h-16 rounded-lg object-cover border border-[#EFEBE6]" iconClassName="w-6 h-6" />
        <div className="min-w-0">
          <p className="font-medium text-[#1A1A1A] leading-snug">{r.name}</p>
          <p className="text-sm text-[#6E675F]">{r.dosage}</p>
        </div>
        {current?.newest && <span className="ml-auto"><NewestTag testid={`lab-result-newest-${r.id}`} /></span>}
      </div>
      <div className="mb-5">
        <DetailRow label="Purity (HPLC)" value={current?.purity || r.purity} testid={`lab-result-purity-${r.id}`} />
        <DetailRow label="Lot Number" value={current?.lot_number || r.lot_number} testid={`lab-result-lot-${r.id}`} />
        <DetailRow label="Test Date" value={current ? formatCoaDate(current.test_date) : r.coa_test_date} testid={`lab-result-date-${r.id}`} />
        <DetailRow label="Tested By" value={current?.lab || r.coa_lab} testid={`lab-result-lab-${r.id}`} />
      </div>
      {r.archive?.length > 1 && (
        <div className="mb-5">
          <CoaArchiveList archive={r.archive} selectedId={current?.id} onSelect={(rec) => setSelectedId(rec.id)} productId={r.id} compact />
        </div>
      )}
      <div className="mt-auto flex flex-col gap-2.5">
        <a href={url} target="_blank" rel="noopener noreferrer" data-testid={`view-lab-report-${r.id}`}
          className="inline-flex items-center justify-center gap-2 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-6 py-3 rounded-none hover:bg-[#75665A] transition-colors">
          <FileText className="w-4 h-4" /> View Lab Report
        </a>
        <div className="flex items-center justify-between gap-2">
          <Link to={`/lab-results/${r.id}`} data-testid={`lab-result-archive-link-${r.id}`}
            className="inline-flex items-center gap-1.5 text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A] py-1.5">
            <History className="w-3.5 h-3.5" /> Archive view
          </Link>
          <Link to={`/product/${r.id}`} data-testid={`lab-result-product-link-${r.id}`}
            className="inline-flex items-center gap-1.5 text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A] py-1.5">
            View Product <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function LabResults() {
  const [results, setResults] = useState(null);

  useEffect(() => {
    api.get("/lab-results").then(({ data }) => setResults(data)).catch(() => setResults([]));
  }, []);

  return (
    <div className="relative z-10 max-w-7xl mx-auto px-6 lg:px-8 py-16">
      <Seo title="Lab Results" description="Third-party lab results and certificates of analysis for Eternal Biolabs research peptides." path="/lab-results" />
      <div className="max-w-2xl mb-12">
        <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#8C7B6B] mb-3">Verified Quality</p>
        <h1 className="font-display text-xl sm:text-3xl uppercase tracking-wide text-[#1A1A1A]">Lab Results</h1>
        <p className="text-base text-[#6E675F] mt-4 leading-relaxed">
          Every batch is independently tested for identity and purity. Browse the latest third-party lab reports
          for our catalog below — each product keeps a dated archive of every certificate we have published.
        </p>
      </div>

      {results === null ? (
        <div className="flex justify-center py-24" data-testid="lab-results-loading">
          <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
        </div>
      ) : results.length === 0 ? (
        <div className="text-center py-24 border border-dashed border-[#DDD7CF] rounded-lg" data-testid="lab-results-empty">
          <FlaskConical className="w-10 h-10 text-[#8C7B6B] mx-auto mb-4" />
          <p className="text-[#6E675F]">Lab reports are being uploaded — check back soon or contact us for a specific batch.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-6" data-testid="lab-results-grid">
          {results.map((r) => <LabResultCard key={r.id} r={r} />)}
        </div>
      )}

      <p className="text-xs text-[#6E675F] mt-16 border-t border-[#DDD7CF] pt-6">
        For laboratory research use only. Not for human or veterinary consumption.
      </p>
    </div>
  );
}
