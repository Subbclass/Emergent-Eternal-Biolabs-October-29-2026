import { useState, useMemo } from "react";
import { Calculator } from "lucide-react";
import { Input } from "./ui/input";
import { Label } from "./ui/label";

// Parses a leading number out of a dosage string like "10mg", "5000IU", "1500mg"
const parseAmount = (dosage) => {
  const m = (dosage || "").match(/([\d.]+)\s*(mg|mcg|iu|ml)?/i);
  if (!m) return { value: 5, unit: "mg" };
  const unit = (m[2] || "mg").toLowerCase();
  return { value: parseFloat(m[1]) || 5, unit: unit === "iu" ? "mg" : unit };
};

export const ReconstitutionCalculator = ({ dosage }) => {
  const seed = useMemo(() => parseAmount(dosage), [dosage]);
  const [peptideMg, setPeptideMg] = useState(seed.value);
  const [waterMl, setWaterMl] = useState(2);
  const [doseMcg, setDoseMcg] = useState(250);

  const totalMcg = (parseFloat(peptideMg) || 0) * 1000;
  const water = parseFloat(waterMl) || 0;
  const concMcgPerMl = water > 0 ? totalMcg / water : 0; // mcg per mL
  const concMgPerMl = concMcgPerMl / 1000;
  const dose = parseFloat(doseMcg) || 0;
  const drawMl = concMcgPerMl > 0 ? dose / concMcgPerMl : 0;
  const drawUnits = drawMl * 100; // insulin syringe units (U-100: 1 mL = 100 units)
  const dosesPerVial = dose > 0 ? Math.floor(totalMcg / dose) : 0;

  return (
    <div className="border border-[#DDD7CF] rounded-lg bg-white p-6" data-testid="reconstitution-calculator">
      <div className="flex items-center gap-2 mb-1">
        <Calculator className="w-5 h-5 text-[#8C7B6B]" />
        <h3 className="font-display text-base uppercase tracking-wide text-[#1A1A1A]">Reconstitution Calculator</h3>
      </div>
      <p className="text-xs text-[#6E675F] mb-5">Estimate concentration and draw volume for your research protocol.</p>

      <div className="grid grid-cols-3 gap-4">
        <div>
          <Label htmlFor="calc-peptide" className="text-xs">Peptide (mg)</Label>
          <Input id="calc-peptide" data-testid="calc-peptide-mg" type="number" min="0" step="0.5" value={peptideMg} onChange={(e) => setPeptideMg(e.target.value)} className="mt-1" />
        </div>
        <div>
          <Label htmlFor="calc-water" className="text-xs">Bac. Water (mL)</Label>
          <Input id="calc-water" data-testid="calc-water-ml" type="number" min="0" step="0.5" value={waterMl} onChange={(e) => setWaterMl(e.target.value)} className="mt-1" />
        </div>
        <div>
          <Label htmlFor="calc-dose" className="text-xs">Dose (mcg)</Label>
          <Input id="calc-dose" data-testid="calc-dose-mcg" type="number" min="0" step="50" value={doseMcg} onChange={(e) => setDoseMcg(e.target.value)} className="mt-1" />
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-6">
        <Stat label="Concentration" value={`${concMgPerMl.toFixed(2)} mg/mL`} testid="calc-concentration" />
        <Stat label="Draw Volume" value={`${drawMl.toFixed(3)} mL`} testid="calc-draw-ml" />
        <Stat label="Syringe Units" value={`${drawUnits.toFixed(0)} IU`} testid="calc-draw-units" highlight />
        <Stat label="Doses / Vial" value={`${dosesPerVial}`} testid="calc-doses" />
      </div>
      <p className="text-[10px] text-[#6E675F] mt-4">
        Units are for a U-100 insulin syringe (1 mL = 100 units). For research calculation only — not dosing guidance for human use.
      </p>
    </div>
  );
};

const Stat = ({ label, value, testid, highlight }) => (
  <div className={`rounded-lg p-3 text-center ${highlight ? "bg-[#8C7B6B] text-white" : "bg-[#EFEBE6]"}`}>
    <p className={`text-[10px] tracking-[0.15em] uppercase font-semibold ${highlight ? "text-white/80" : "text-[#6E675F]"}`}>{label}</p>
    <p className={`text-base font-semibold mt-1 ${highlight ? "text-white" : "text-[#1A1A1A]"}`} data-testid={testid}>{value}</p>
  </div>
);
