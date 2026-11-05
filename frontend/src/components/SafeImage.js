import { useEffect, useState } from "react";
import { FlaskConical } from "lucide-react";

// Renders a quiet placeholder instead of the browser's broken-image icon when a photo can't be fetched.
export const SafeImage = ({ src, alt, className = "", iconClassName = "w-8 h-8", testid, ...rest }) => {
  const [failed, setFailed] = useState(!src);
  useEffect(() => setFailed(!src), [src]);
  if (failed) {
    return (
      <div className={`flex items-center justify-center bg-[#F3EFE9] text-[#B8AC9E] ${className}`} role="img" aria-label={alt} data-testid={testid ? `${testid}-fallback` : undefined}>
        <FlaskConical className={iconClassName} strokeWidth={1.25} />
      </div>
    );
  }
  return <img src={src} alt={alt} className={className} onError={() => setFailed(true)} data-testid={testid} {...rest} />;
};
