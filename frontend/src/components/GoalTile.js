import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { familiesForGoal, popularNames } from "../lib/goals";

export const GoalTile = ({ goal, families, index = 0 }) => {
  const Icon = goal.icon;
  const inGoal = familiesForGoal(families, goal);
  const hero = inGoal[0];
  const popular = popularNames(families, goal);
  const noun = `${goal.slug === "research-supplies" ? "suppl" : "peptide"}${inGoal.length === 1 ? (goal.slug === "research-supplies" ? "y" : "") : "s"}`.replace("supplys", "supplies");
  return (
    <Link
      to={`/shop/${goal.slug}`}
      data-testid={`goal-tile-${goal.slug}`}
      className={`group relative overflow-hidden rounded-2xl border bg-gradient-to-br ${goal.gradient} p-6 sm:p-7 flex flex-col min-h-[260px] transition-all duration-300 hover:-translate-y-1 hover:shadow-[0_24px_50px_-24px_rgba(26,26,26,0.35)] animate-fade-in`}
      style={{ borderColor: goal.border, animationDelay: `${Math.min(index, 6) * 70}ms` }}
    >
      {hero && (
        <img
          src={hero.image_url}
          alt=""
          aria-hidden="true"
          loading="lazy"
          className="pointer-events-none absolute -right-6 -bottom-8 w-44 sm:w-52 opacity-90 mix-blend-multiply transition-transform duration-500 group-hover:scale-105 group-hover:-rotate-2"
        />
      )}
      <div className="flex items-start justify-between gap-3 relative">
        <span className="w-11 h-11 rounded-full bg-white/70 backdrop-blur flex items-center justify-center" style={{ color: goal.iconColor }}>
          <Icon className="w-5 h-5" />
        </span>
        <span
          className="text-[10px] tracking-[0.15em] uppercase font-semibold px-2.5 py-1 rounded-full"
          style={{ background: goal.badgeBg, color: goal.badgeText }}
          data-testid={`goal-tile-count-${goal.slug}`}
        >
          {inGoal.length} {noun}
        </span>
      </div>
      <div className="relative mt-auto pt-10 max-w-[70%]">
        <h3 className="font-product text-lg sm:text-xl font-semibold tracking-wide text-[#1A1A1A]">{goal.name}</h3>
        <p className="text-sm text-[#6E675F] mt-1.5 leading-relaxed">{goal.tagline}</p>
        {popular.length > 0 && (
          <p className="text-xs text-[#1A1A1A]/70 mt-3" data-testid={`goal-tile-popular-${goal.slug}`}>
            <span className="font-semibold">Popular:</span> {popular.join(", ")}{inGoal.length > popular.length ? " & more" : ""}
          </p>
        )}
        <span className="inline-flex items-center gap-2 mt-5 text-xs tracking-[0.18em] uppercase font-semibold text-[#1A1A1A] group-hover:gap-3 transition-all duration-300">
          View products <ArrowRight className="w-4 h-4" />
        </span>
      </div>
    </Link>
  );
};
