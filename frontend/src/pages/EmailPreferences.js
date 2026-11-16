import { useEffect, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { MailX, MailCheck, Loader2 } from "lucide-react";
import api from "../lib/api";

// Standalone pages reached from email links — rendered outside the access gate so they always work.
const Shell = ({ children, testid }) => (
  <div className="min-h-screen bg-[#F7F5F2] flex items-center justify-center px-6" data-testid={testid}>
    <div className="w-full max-w-md bg-white border border-[#DDD7CF] rounded-lg p-8 text-center">
      <p className="font-display text-sm tracking-[0.3em] text-[#1A1A1A] mb-6">ETERNAL BIOLABS</p>
      {children}
      <p className="text-[11px] text-[#9A9088] mt-8">Order confirmations and shipping updates are unaffected by this preference.</p>
      <Link to="/" className="inline-block mt-3 text-xs tracking-[0.2em] uppercase text-[#8C7B6B] hover:text-[#1A1A1A]" data-testid="email-prefs-home">Back to the site</Link>
    </div>
  </div>
);

export default function Unsubscribe() {
  const { token } = useParams();
  const [info, setInfo] = useState(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);

  useEffect(() => { api.get(`/newsletter/unsubscribe/${token}`).then(({ data }) => setInfo(data)).catch(() => setInfo({ status: "unknown" })); }, [token]);

  const unsubscribe = async () => {
    setBusy(true);
    try {
      const { data } = await api.post(`/newsletter/unsubscribe/${token}`, { reason });
      setDone(data);
    } catch {
      setInfo({ status: "unknown" });
    } finally {
      setBusy(false);
    }
  };

  if (!info) return <Shell testid="unsubscribe-page"><Loader2 className="w-6 h-6 animate-spin mx-auto text-[#8C7B6B]" /></Shell>;
  if (info.status === "unknown") {
    return <Shell testid="unsubscribe-page"><h1 className="text-lg font-semibold mb-2" data-testid="unsubscribe-title">This link isn't valid</h1><p className="text-sm text-[#6E675F]">It may be from an old email. Open the latest email from us and use its unsubscribe link, or manage emails from your account page.</p></Shell>;
  }
  if (info.status === "preview") {
    return <Shell testid="unsubscribe-page"><h1 className="text-lg font-semibold mb-2" data-testid="unsubscribe-title">Preview link</h1><p className="text-sm text-[#6E675F]">In a real campaign this page unsubscribes the recipient in one click.</p></Shell>;
  }
  if (info.status === "test") {
    return <Shell testid="unsubscribe-page"><h1 className="text-lg font-semibold mb-2" data-testid="unsubscribe-title">Test email</h1><p className="text-sm text-[#6E675F]">This came from a test send — nothing changes for {info.email}.</p></Shell>;
  }
  if (done || info.status === "unsubscribed") {
    return (
      <Shell testid="unsubscribe-page">
        <MailX className="w-8 h-8 mx-auto text-[#8C7B6B] mb-3" />
        <h1 className="text-lg font-semibold mb-2" data-testid="unsubscribe-title">You're unsubscribed</h1>
        <p className="text-sm text-[#6E675F]">{(done || info).email} won't receive marketing emails from us again. Changed your mind later? Re-join from the sign-up form on our site.</p>
      </Shell>
    );
  }
  return (
    <Shell testid="unsubscribe-page">
      <h1 className="text-lg font-semibold mb-2" data-testid="unsubscribe-title">Unsubscribe {info.email}?</h1>
      <p className="text-sm text-[#6E675F] mb-4">You'll stop receiving our research notes and offers immediately.</p>
      <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (optional)" data-testid="unsubscribe-reason"
        className="w-full h-10 px-3 text-sm border border-[#DDD7CF] mb-3 focus:outline-none focus:border-[#8C7B6B]" />
      <button type="button" onClick={unsubscribe} disabled={busy} data-testid="unsubscribe-button"
        className="w-full h-11 text-xs tracking-[0.2em] uppercase font-bold bg-[#1A1A1A] text-white hover:bg-[#8C7B6B] transition-colors disabled:opacity-60">
        {busy ? "One moment…" : "Unsubscribe"}
      </button>
    </Shell>
  );
}

export function NewsletterConfirm() {
  const { token } = useParams();
  const [result, setResult] = useState(null);
  useEffect(() => {
    api.post(`/newsletter/confirm/${token}`).then(({ data }) => setResult(data)).catch((e) => setResult({ status: "error", detail: e.response?.data?.detail }));
  }, [token]);
  if (!result) return <Shell testid="newsletter-confirm-page"><Loader2 className="w-6 h-6 animate-spin mx-auto text-[#8C7B6B]" /></Shell>;
  if (result.status !== "subscribed") {
    return <Shell testid="newsletter-confirm-page"><h1 className="text-lg font-semibold mb-2" data-testid="newsletter-confirm-title">Link expired</h1><p className="text-sm text-[#6E675F]">{result.detail || "This confirmation link is no longer valid."} Sign up again from the site to get a fresh one.</p></Shell>;
  }
  return (
    <Shell testid="newsletter-confirm-page">
      <MailCheck className="w-8 h-8 mx-auto text-emerald-700 mb-3" />
      <h1 className="text-lg font-semibold mb-2" data-testid="newsletter-confirm-title">Welcome back</h1>
      <p className="text-sm text-[#6E675F]">{result.email} is subscribed again. You can unsubscribe from any email with one click.</p>
    </Shell>
  );
}
