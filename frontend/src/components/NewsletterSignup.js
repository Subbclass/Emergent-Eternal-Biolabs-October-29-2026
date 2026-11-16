import { useState } from "react";
import { Mail, Loader2, Check } from "lucide-react";
import api from "../lib/api";

// Footer newsletter form. A previously-unsubscribed address gets a confirmation email instead of being re-added.
export const NewsletterSignup = () => {
  const [email, setEmail] = useState("");
  const [website, setWebsite] = useState("");
  const [state, setState] = useState({ busy: false, done: "", error: "" });

  const submit = async (e) => {
    e.preventDefault();
    setState({ busy: true, done: "", error: "" });
    try {
      const { data } = await api.post("/newsletter/subscribe", { email, website });
      setState({ busy: false, error: "", done: data.status === "confirm_sent" ? "confirm" : "subscribed" });
    } catch (err) {
      setState({ busy: false, done: "", error: err.response?.data?.detail || "Could not sign you up — try again" });
    }
  };

  if (state.done) {
    return (
      <p className="text-sm text-[#1A1A1A] flex items-start gap-2" data-testid="newsletter-success">
        <Check className="w-4 h-4 text-emerald-700 mt-0.5 shrink-0" />
        {state.done === "confirm"
          ? "You unsubscribed before, so we've emailed you a link to confirm you'd like to hear from us again."
          : "You're on the list. We email occasionally about new batches and research notes — unsubscribe any time."}
      </p>
    );
  }
  return (
    <form onSubmit={submit} className="max-w-md" data-testid="newsletter-form">
      <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#8C7B6B] mb-2">Research notes</p>
      <p className="text-sm text-[#6E675F] mb-3">New batches, lab results and research notes — a few emails a month, unsubscribe in one click.</p>
      <div className="flex gap-2">
        <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@lab.ca" data-testid="newsletter-email"
          className="flex-1 h-10 px-3 text-sm bg-white border border-[#DDD7CF] focus:outline-none focus:border-[#8C7B6B]" />
        <input type="text" value={website} onChange={(e) => setWebsite(e.target.value)} tabIndex={-1} autoComplete="off" aria-hidden="true" className="hidden" name="website" />
        <button type="submit" disabled={state.busy} data-testid="newsletter-submit"
          className="h-10 px-5 text-xs tracking-[0.2em] uppercase font-bold bg-[#1A1A1A] text-white hover:bg-[#8C7B6B] transition-colors disabled:opacity-60 flex items-center gap-2">
          {state.busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Mail className="w-4 h-4" />} Join
        </button>
      </div>
      {state.error && <p className="text-xs text-red-700 mt-2" data-testid="newsletter-error">{state.error}</p>}
    </form>
  );
};
