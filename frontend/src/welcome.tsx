// The welcome message: a pop-up when MAGPIE opens (App.tsx), until "Don't show again".
// Settings › Window brings it back.

import { api } from "./api";
import { showNotice } from "./components/ConfirmDialog";

/** Shows it; answers true when the user never wants to see it again. */
export async function showWelcome(): Promise<boolean> {
  const answer = await showNotice("Thanks for downloading!", (
    <>
      <p>
        Nothing is perfect, so if you see any bugs or a feature that's missing, please{" "}
        <button className="link-button" onClick={() => void api("/api/about/open", { what: "issues" }).catch(() => undefined)}>submit an issue on GitHub</button>.
      </p>
      <p className="welcome-love">with love, @moonexe on yt</p>
    </>
  ), { ok: "Let's go", other: "Don't show again" });
  return answer === "other";
}
