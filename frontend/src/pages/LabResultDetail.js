import { useState, useEffect } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, ExternalLink, FileText, ArrowRight } from "lucide-react";
import api from "../lib/api";
import { Seo } from "../components/Seo";
import { SafeImage } from "../components/SafeImage";
import { CoaArchiveList, NewestTag, formatCoaDate } from "../components/CoaArchiveList";

const isImage = (url) => /\.(png|jpe?g|webp)(\?|$)/i.test(url || "");
const isPdf = (url) => /\.pdf(\?|$)/i.test(url || "");

function Viewer({ record, name }) {
  if (!record) return null;
  if (record.source === "link") {
    return (
      <div className="flex flex-col items-center justify-center text-center border border-dashed border-[#DDD7CF] bg-white p-10 min-h-[320px]" data-testid="coa-viewer-external">
        <ExternalLink className="w-8 h-8 text-[#8C7B6B] mb-4" />
        <p className="text-sm text-[#6E675F] max-w-sm">
          This certificate is hosted by the testing laboratory. Open it to verify the result on their site.
        </p>
        <a href={record.url} target="_blank" rel="noopener noreferrer" data-testid="coa-open-external"
          className="mt-5 inline-flex items-center gap-2 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-6 py-3 rounded-none hover:bg-[#75665A] transition-colors">
          <FileText className="w-4 h-4" /> Open certificate
        </a>
      </div>
    );
  }
  if (isImage(record.url)) {
    return <img src={record.url} alt={`${name} certificate of analysis ${formatCoaDate(record.test_date)}`} className="w-full bg-white border border-[#DDD7CF]" data-testid="coa-viewer-image" />;
  }
  if (isPdf(record.url)) {
    return <iframe title={`${name} certificate of analysis`} src={`${record.url}#toolbar=0&view=FitH`} className="w-full h-[75vh] min-h-[480px] bg-white border border-[#DDD7CF]" data-testid="coa-viewer-pdf" />;
  }
  return (
    <a href={record.url} target="_blank" rel="noopener noreferrer" className="underline text-[#8C7B6B]" data-testid="coa-viewer-download">Download certificate</a>
  );
}

function MetaRow({ label, value, testid }) {
  if (!value) return null;
  return (
    <div className="flex justify-between gap-3 py-2 border-b border-[#EFEBE6] last:border-0">
      <span className="text-[10px] tracking-[0.12em] uppercase text-[#6E675F]">{label}</span>
      <span className="text-xs font-semibold text-[#1A1A1A] text-right" data-testid={testid}>{value}</span>
    </div>
  );
}

// /lab-results/:productId — the newest certificate opens by default; the archive on the side swaps the viewer.
export default function LabResultDetail() {
  const { productId } = useParams();
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    api.get(`/lab-results/${productId}`).then(({ data: d }) => setData(d)).catch(() => setError(true));
  }, [productId]);

  if (error) {
    return (
      <div className="relative z-10 max-w-3xl mx-auto px-6 py-24 text-center" data-testid="coa-not-found">
        <p className="text-[#6E675F]">No lab results are published for this product yet.</p>
        <Link to="/lab-results" className="inline-flex items-center gap-2 mt-6 text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B]"><ArrowLeft className="w-4 h-4" /> All lab results</Link>
      </div>
    );
  }
  if (!data) {
    return <div className="flex justify-center py-24" data-testid="coa-loading"><div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" /></div>;
  }

  const archive = data.archive || [];
  const current = archive.find((a) => a.id === params.get("coa")) || archive[0] || null;
  const select = (rec) => setParams(rec.newest ? {} : { coa: rec.id }, { replace: true });

  return (
    <div className="relative z-10 max-w-7xl mx-auto px-6 lg:px-8 py-12">
      <Seo title={`${data.name} ${data.dosage} — Lab Results`} description={`Certificates of analysis for ${data.name} ${data.dosage}, newest first.`} path={`/lab-results/${data.id}`} />
      <Link to="/lab-results" data-testid="coa-back-link" className="inline-flex items-center gap-2 text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A]">
        <ArrowLeft className="w-4 h-4" /> All lab results
      </Link>

      <div className="flex items-center gap-4 mt-6 mb-8">
        <SafeImage src={data.image_url} alt={data.name} className="w-16 h-16 rounded-lg object-cover border border-[#EFEBE6] bg-white" iconClassName="w-6 h-6" />
        <div>
          <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#8C7B6B]">Certificate of Analysis</p>
          <h1 className="font-display text-xl sm:text-3xl uppercase tracking-wide text-[#1A1A1A]" data-testid="coa-product-title">{data.name} <span className="text-[#6E675F] normal-case text-base">{data.dosage}</span></h1>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_320px] gap-8 items-start">
        <div>
          <div className="flex items-center justify-between gap-3 mb-3">
            <p className="text-sm text-[#1A1A1A] font-medium" data-testid="coa-current-label">
              Test dated {current ? formatCoaDate(current.test_date) : "—"}
              {current?.newest && <span className="ml-2 align-middle"><NewestTag testid="coa-current-newest" /></span>}
            </p>
            {current && (
              <a href={current.url} target="_blank" rel="noopener noreferrer" data-testid="coa-open-current" className="text-xs tracking-[0.12em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A] inline-flex items-center gap-1.5">
                Open <ExternalLink className="w-3.5 h-3.5" />
              </a>
            )}
          </div>
          <Viewer record={current} name={data.name} />
        </div>

        <aside className="lg:sticky lg:top-24 flex flex-col gap-6">
          <div className="border border-[#DDD7CF] bg-white p-5">
            <MetaRow label="Purity (HPLC)" value={current?.purity || data.purity} testid="coa-meta-purity" />
            <MetaRow label="Lot Number" value={current?.lot_number || data.lot_number} testid="coa-meta-lot" />
            <MetaRow label="Test Date" value={current ? formatCoaDate(current.test_date) : data.coa_test_date} testid="coa-meta-date" />
            <MetaRow label="Tested By" value={current?.lab || data.coa_lab} testid="coa-meta-lab" />
          </div>
          <CoaArchiveList archive={archive} selectedId={current?.id} onSelect={select} productId={data.id} />
          <Link to={`/product/${data.id}`} data-testid="coa-product-link" className="inline-flex items-center justify-center gap-2 border border-[#8C7B6B] text-[#8C7B6B] text-xs tracking-[0.15em] uppercase font-semibold px-6 py-3 rounded-none hover:bg-[#8C7B6B] hover:text-white transition-colors duration-300">
            View Product <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </aside>
      </div>

      <p className="text-xs text-[#6E675F] mt-16 border-t border-[#DDD7CF] pt-6">For laboratory research use only. Not for human or veterinary consumption.</p>
    </div>
  );
}
