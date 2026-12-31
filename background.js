// background.js
const detected = new Map(); // tabId -> Map(url -> { url, kind })

function record(tabId, url, kind) {
  if (tabId < 0) return;
  if (!detected.has(tabId)) detected.set(tabId, new Map());
  detected.get(tabId).set(url, { url, kind });
  chrome.storage.session.set({
    [`streams_${tabId}`]: Array.from(detected.get(tabId).values())
  });
}

// 1) URL-pattern sniff
chrome.webRequest.onBeforeRequest.addListener(
  (details) => {
    const url = details.url;
    if (/\.m3u8(\?|$)/i.test(url))  return record(details.tabId, url, 'hls');
    if (/\.mpd(\?|$)/i.test(url))   return record(details.tabId, url, 'dash');
    if (/\.(mp4|webm|m4v|mov|flv|mkv|ogv)(\?|$)/i.test(url))
      return record(details.tabId, url, 'file');
  },
  { urls: ['<all_urls>'] }
);

// 2) Content-Type sniff — catches URLs like /videoplayback?...
chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    const ct = (details.responseHeaders || [])
      .find(h => h.name.toLowerCase() === 'content-type');
    if (!ct) return;
    const v = ct.value.toLowerCase();
    if (v.includes('mpegurl'))             record(details.tabId, details.url, 'hls');
    else if (v.includes('dash+xml'))       record(details.tabId, details.url, 'dash');
    else if (v.startsWith('video/'))       record(details.tabId, details.url, 'file');
  },
  { urls: ['<all_urls>'] },
  ['responseHeaders']
);

// Clear per-tab state on navigation and tab close
chrome.tabs.onUpdated.addListener((tabId, info) => {
  if (info.status === 'loading' && info.url) {
    detected.delete(tabId);
    chrome.storage.session.remove(`streams_${tabId}`);
  }
});
chrome.tabs.onRemoved.addListener((tabId) => {
  detected.delete(tabId);
  chrome.storage.session.remove(`streams_${tabId}`);
});