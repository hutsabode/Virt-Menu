// Shows virtual-virtman's second window in the VM's browser. The picture, the mouse and the keys go through noVNC, which is in core/ and vendor/.
import RFB from "./core/rfb.js";

const by = id => document.getElementById(id);
const AGAIN = 3000;                 // milliseconds until the next try, while virtual-virtman can't be reached
let code = decodeURIComponent(location.hash.slice(1)), rfb = null;

function say(text, ask = false) {
    // Put words in the place of the screen. ask: with the field for the code.
    by("text").textContent = text;
    by("ask").hidden = !ask;
    by("words").hidden = false;
    if (ask) by("code").focus();
}

async function begin() {
    // Ask first and open the screen then. A connection that is refused tells a page nothing about the reason.
    if (!code) return say("Type the code that virtual-virtman shows on its page “On this VM's monitors”.", true);
    let answer;
    try {
        answer = await (await fetch("/ask/" + encodeURIComponent(code), { cache: "no-store" })).text();
    } catch {
        say("virtual-virtman doesn't answer. It has to be open on the computer that this VM runs on, and turned on for this VM. This page connects by itself when it is there.");
        return setTimeout(begin, AGAIN);
    }
    if (answer === "code") { code = ""; return say("That code isn't right. virtual-virtman shows it on its page “On this VM's monitors”.", true); }
    if (answer === "missing") return say("A program is missing on the computer that this VM runs on. virtual-virtman's page “On this VM's monitors” says which one.");
    say("virtual-virtman is starting…");
    show();
}

function show() {
    by("screen").replaceChildren();
    rfb = new RFB(by("screen"), `ws://${location.host}/screen/${encodeURIComponent(code)}`, { shared: true, wsProtocols: ["binary"] });
    rfb.resizeSession = true;       // virtual-virtman gets as large as this window
    rfb.scaleViewport = true;       // for a second window on a monitor of another size: the same picture, scaled
    rfb.qualityLevel = 9;           // the way is inside one computer, so nothing has to be saved
    rfb.compressionLevel = 0;
    rfb.addEventListener("connect", () => { by("words").hidden = true; rfb.focus(); });
    rfb.addEventListener("disconnect", () => { say("The connection to virtual-virtman ended. It comes back by itself."); setTimeout(begin, AGAIN); });
}

by("ask").addEventListener("submit", e => {
    e.preventDefault();
    code = by("code").value.trim();
    history.replaceState(null, "", "#" + encodeURIComponent(code));     // so that a bookmark of the page has it
    begin();
});
by("fill").addEventListener("click", () => {
    document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
    if (rfb) rfb.focus();           // the keys belong to virtual-virtman and not to this button
});
document.addEventListener("fullscreenchange", () => { by("fill").textContent = document.fullscreenElement ? "Back to a window" : "Fill monitor"; });
begin();
