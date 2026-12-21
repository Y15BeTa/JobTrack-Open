// JobTrack 书签桥：读取整棵书签树（含账号书签）并推送到本机 JobTrack。
// 触发：Chrome 启动 / 安装 / 书签变化（防抖）/ 每 30 分钟 / 手动。
const API = "http://127.0.0.1:18728/api/bookmarks/sync";
const PERIOD_MIN = 30;

async function saveResult(msg) {
  const r = { time: Date.now(), msg };
  await chrome.storage.local.set({ lastResult: r });
}

async function getResult() {
  const { lastResult } = await chrome.storage.local.get("lastResult");
  return lastResult || { time: 0, msg: "尚未同步" };
}

async function syncNow(reason) {
  try {
    const tree = await chrome.bookmarks.getTree();
    const resp = await fetch(API, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tree, reason })
    });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    const d = await resp.json();
    const kept = d.kept ? `，保留进度 ${d.kept}` : "";
    await saveResult(`新增 ${d.new}，更新 ${d.updated}，删除 ${d.deleted}${kept}，未变 ${d.skipped}（共 ${d.total}）`);
  } catch (e) {
    await saveResult("连接失败：请确认 JobTrack 已在运行（127.0.0.1:18728）");
  }
}

let timer = null;
function scheduleSync(reason) {
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => syncNow(reason), 3000);
}

chrome.runtime.onStartup.addListener(() => syncNow("startup"));
chrome.runtime.onInstalled.addListener(() => syncNow("installed"));
for (const ev of ["onCreated", "onChanged", "onRemoved", "onMoved",
                  "onChildrenReordered", "onImportEnded"]) {
  if (chrome.bookmarks[ev]) {
    chrome.bookmarks[ev].addListener(() => scheduleSync(ev));
  }
}
chrome.alarms.create("periodic", { periodInMinutes: PERIOD_MIN });
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "periodic") syncNow("alarm");
});
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "sync") {
    syncNow("manual").then(getResult).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "status") {
    getResult().then(sendResponse);
    return true;
  }
  return false;
});
