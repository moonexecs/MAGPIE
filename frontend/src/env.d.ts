// Vite turns CSS imports into a <link>; tell TypeScript that's fine.
declare module "*.css";
// Vite turns image imports into a URL (or an inlined data: URI for small files).
declare module "*.png" {
  const src: string;
  export default src;
}
