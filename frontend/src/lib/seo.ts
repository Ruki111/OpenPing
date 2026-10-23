// Head tags for the public pages. Site-wide defaults (image, site name, card type) live in __root.tsx.

export const SITE_URL = "https://openping.in"

export function seo({ path, title, description }: { path: string; title: string; description: string }) {
  const url = SITE_URL + path
  return {
    meta: [
      { title },
      { name: "description", content: description },
      { property: "og:title", content: title },
      { property: "og:description", content: description },
      { property: "og:url", content: url },
      { name: "twitter:title", content: title },
      { name: "twitter:description", content: description },
    ],
    links: [{ rel: "canonical", href: url }],
  }
}
