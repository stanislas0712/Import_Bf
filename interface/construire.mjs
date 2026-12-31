// Compile le front : node interface/construire.mjs [--watch]
// - JS : un point d'entrée par page (interface/js/*.js sauf modules partagés) → static/js/dist/
// - CSS : site.css (commun) + une feuille par page (interface/css/pages/) → static/css/dist/
// Aucun CDN : tout est servi par le site. Les fichiers produits sont commités.
import * as esbuild from "esbuild";

const watch = process.argv.includes("--watch");
const banner = { js: "/* ImportFaso : inclut Alpine.js (MIT) et @vue/reactivity (MIT), voir *.LEGAL.txt */" };
const common = { banner, bundle: true, minify: true, legalComments: "linked", logLevel: "info", target: ["es2020"] };

const builds = [
  {
    ...common,
    entryPoints: ["interface/js/theme.js", "interface/js/site.js", "interface/js/accueil.js", "interface/js/catalogue.js", "interface/js/produit.js", "interface/js/commande.js", "interface/js/compte.js", "interface/js/tableau.js"],
    outdir: "static/js/dist",
    format: "iife",
  },
  {
    ...common,
    entryPoints: { site: "interface/css/site.css", ...Object.fromEntries(
      ["accueil", "catalogue", "produit", "commande", "compte", "prose", "gestionnaire", "entreprise", "tableau"].map((p) => [`pages/${p}`, `interface/css/pages/${p}.css`]),
    ) },
    outdir: "static/css/dist",
    // Polices servies telles quelles depuis static/polices/ (chemin relatif au fichier produit).
    external: ["*.woff2"],
  },
];

if (watch) {
  for (const options of builds) await (await esbuild.context(options)).watch();
} else {
  await Promise.all(builds.map((options) => esbuild.build(options)));
}
