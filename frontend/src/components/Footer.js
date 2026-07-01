import { Sun } from "lucide-react";

export const Footer = () => (
  <footer className="relative z-10 border-t border-[#E0E0D8] mt-24 bg-[#F5F5F0]">
    <div className="max-w-7xl mx-auto px-6 lg:px-8 py-12">
      <div className="flex items-center gap-2 mb-4">
        <Sun className="w-5 h-5 text-[#D4AF37]" />
        <span className="font-display text-xl font-semibold text-[#1A1A1A]">Solara Peptides</span>
      </div>
      <p className="text-xs text-[#666660] max-w-2xl leading-relaxed" data-testid="footer-disclaimer">
        All products sold are intended strictly for laboratory research purposes only and are not
        for human or veterinary use. By purchasing, you confirm you are a qualified researcher.
      </p>
      <p className="text-xs text-[#666660] mt-6">© {new Date().getFullYear()} Solara Peptides. Payment via Interac e-Transfer.</p>
    </div>
  </footer>
);
