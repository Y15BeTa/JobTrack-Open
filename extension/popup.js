const statusEl = document.getElementById("status");
const button = document.getElementById("sync");

function render(r) {
  if (!r || !r.time) {
    statusEl.textContent = "尚未同步";
    return;
  }
  const t = new Date(r.time).toLocaleTimeString();
  statusEl.textContent = `上次 ${t}\n${r.msg}`;
}

chrome.runtime.sendMessage({ type: "status" }, render);

button.addEventListener("click", () => {
  button.disabled = true;
  statusEl.textContent = "同步中…";
  chrome.runtime.sendMessage({ type: "sync" }, (r) => {
    button.disabled = false;
    render(r);
  });
});
