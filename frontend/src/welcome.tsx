// The welcome message: a pop-up when MAGPIE opens (App.tsx), until "Don't show again".
// Settings › Window brings it back.

import { api } from "./api";
import { showNotice } from "./components/ConfirmDialog";

const open = (what: "issues" | "channel") => void api("/api/about/open", { what }).catch(() => undefined);

/** Shows it; answers true when the user never wants to see it again. */
export async function showWelcome(): Promise<boolean> {
  const answer = await showNotice("Thanks for downloading!", (
    <>
      <p>
        Nothing is perfect, so if you see any bugs or a feature that's missing, please{" "}
        <button className="link-button" onClick={() => open("issues")}>submit an issue on GitHub</button>.
      </p>
      <p className="welcome-love">with love, <button className="link-button" onClick={() => open("channel")}>@moonexe</button> on yt</p>
    </>
  ), { ok: "Let's go", other: "Don't show again" });
  return answer === "other";
}
