import { useState } from "react";

const KEY = "eb_access_confirmed";

export const hasConfirmedAccess = () => {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return true;
  }
};

export const AccessGate = ({ onEnter }) => {
  const [leaving, setLeaving] = useState(false);

  const agree = () => {
    try {
      localStorage.setItem(KEY, "1");
    } catch {}
    setLeaving(true);
    setTimeout(onEnter, 450);
  };

  return (
    <div
      data-testid="access-gate"
      className={`fixed inset-0 z-[100] overflow-y-auto bg-[#161310] transition-opacity duration-500 ${leaving ? "opacity-0 pointer-events-none" : "opacity-100"}`}
    >
      <style>{`
        @keyframes gateRise { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: translateY(0); } }
        .gate-rise { opacity: 0; animation: gateRise 0.6s cubic-bezier(0.22, 1, 0.36, 1) forwards; }
      `}</style>

      {/* Warm vignette layers */}
      <div className="pointer-events-none absolute inset-0" style={{ background: "radial-gradient(ellipse 80% 60% at 50% 38%, rgba(140,123,107,0.16), transparent 70%)" }} />
      <div className="pointer-events-none absolute inset-0" style={{ background: "radial-gradient(ellipse 120% 90% at 50% 110%, rgba(0,0,0,0.55), transparent 60%)" }} />

      <div className="relative min-h-full flex items-center justify-center px-6 py-16">
        <div className="w-full max-w-2xl text-center">
          <p className="gate-rise font-display text-xs tracking-[0.4em] text-[#8C7B6B] uppercase" style={{ animationDelay: "0ms" }}>
            Eternal Biolabs
          </p>

          <p className="gate-rise mt-8 text-[11px] font-semibold tracking-[0.35em] uppercase text-[#C9BBA8]" style={{ animationDelay: "120ms" }} data-testid="access-gate-eyebrow">
            Research Use Only &middot; 19+
          </p>

          <h1 className="gate-rise font-display text-3xl sm:text-4xl lg:text-5xl text-[#F7F5F2] mt-4 leading-tight" style={{ animationDelay: "220ms" }}>
            Confirm Your Access
          </h1>

          <div className="gate-rise mx-auto mt-6 h-px w-16 bg-[#8C7B6B]" style={{ animationDelay: "300ms" }} />

          <p className="gate-rise text-base text-[#D8D2C8] leading-relaxed mt-6 max-w-xl mx-auto" style={{ animationDelay: "360ms" }}>
            You must be of legal age in your province and a qualified research professional.
            Every product we offer is intended for in&#8209;vitro laboratory research only —
            never for human or animal consumption.
          </p>

          <p className="gate-rise text-xs text-[#8B8378] leading-relaxed mt-4 max-w-md mx-auto" style={{ animationDelay: "420ms" }}>
            By entering, you confirm you are 19 or older and are accessing this site in a
            qualified research capacity. Products are not for personal, therapeutic, or clinical use.
          </p>

          <div className="gate-rise mt-10" style={{ animationDelay: "500ms" }}>
            <button
              data-testid="access-gate-agree-button"
              onClick={agree}
              className="w-full sm:w-auto sm:min-w-[380px] bg-[#F7F5F2] text-[#1A1A1A] font-semibold text-sm tracking-[0.25em] uppercase rounded-full px-10 py-4 shadow-[0_8px_30px_rgba(0,0,0,0.45)] hover:bg-white hover:shadow-[0_10px_36px_rgba(140,123,107,0.35)] hover:-translate-y-0.5 transition-[background-color,box-shadow,transform] duration-200"
            >
              I Agree &amp; Enter Site
            </button>
          </div>

          <p className="gate-rise mt-8 text-[10px] tracking-[0.3em] uppercase text-[#6E675F]" style={{ animationDelay: "580ms" }} data-testid="access-gate-footer">
            Canadian Owned <span className="text-[#8C7B6B] mx-2">&middot;</span> Third&#8209;Party Tested <span className="text-[#8C7B6B] mx-2">&middot;</span> COAs Available
          </p>
        </div>
      </div>
    </div>
  );
};
