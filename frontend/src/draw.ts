// One drawing function for the Converter and the Image Ripper.
//
// FFmpeg has no SVG decoder, so the window draws SVGs on a <canvas> and hands the
// PNG to the server. Both tabs MUST draw the same way, so the same SVG at the same
// width gives the same file whichever tab saved it. Chromium draws an SVG as vectors
// at the canvas size (not a scaled-up bitmap), so drawing at the full width is sharp.

/** Draw an image (an SVG, or anything the window can show) at w×h and return the PNG.
 *  w/h of 0 = the image's own size. */
export async function drawPng(src: string, w: number, h: number): Promise<Blob> {
  const img = new Image();
  img.src = src;
  await img.decode();
  const canvas = document.createElement("canvas");
  canvas.width = w || img.naturalWidth;
  canvas.height = h || img.naturalHeight;
  const g = canvas.getContext("2d");
  if (!g) throw new Error("no canvas");
  g.imageSmoothingEnabled = true;
  g.imageSmoothingQuality = "high";      // matters when a bitmap (not an SVG) is scaled
  g.drawImage(img, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, "image/png"));
  if (!blob) throw new Error("the drawing failed");
  return blob;
}
