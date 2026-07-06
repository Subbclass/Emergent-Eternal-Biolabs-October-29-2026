import { Helmet } from "react-helmet-async";

const SITE_NAME = "Eternal Biolabs";
const DEFAULT_DESCRIPTION = "Premium research-grade peptides in Canada. Third-party lab tested with transparent COAs. Simple checkout, pay by Interac e-Transfer.";

export const Seo = ({ title, description = DEFAULT_DESCRIPTION, path = "", image, noindex = false, jsonLd }) => {
  const origin = window.location.origin;
  const url = `${origin}${path}`;
  const fullTitle = title ? `${title} | ${SITE_NAME}` : `${SITE_NAME} | Research Peptides — Lab Tested`;
  return (
    <Helmet>
      <title>{fullTitle}</title>
      <meta name="description" content={description} />
      <link rel="canonical" href={url} />
      {noindex && <meta name="robots" content="noindex, nofollow" />}
      <meta property="og:site_name" content={SITE_NAME} />
      <meta property="og:type" content="website" />
      <meta property="og:title" content={fullTitle} />
      <meta property="og:description" content={description} />
      <meta property="og:url" content={url} />
      {image && <meta property="og:image" content={image} />}
      <meta name="twitter:card" content={image ? "summary_large_image" : "summary"} />
      <meta name="twitter:title" content={fullTitle} />
      <meta name="twitter:description" content={description} />
      {image && <meta name="twitter:image" content={image} />}
      {jsonLd && <script type="application/ld+json">{JSON.stringify(jsonLd)}</script>}
    </Helmet>
  );
};
