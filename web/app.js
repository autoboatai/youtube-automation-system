import { initializeApp } from "https://www.gstatic.com/firebasejs/11.6.0/firebase-app.js";
import {
  getAuth,
  GoogleAuthProvider,
  onAuthStateChanged,
  signInWithRedirect,
  signOut,
} from "https://www.gstatic.com/firebasejs/11.6.0/firebase-auth.js";

const $ = (selector) => document.querySelector(selector);
const status = $("#status");
const signInButton = $("#sign-in");
const signOutButton = $("#sign-out");
const createButton = $("#create-job");
const manifestInput = $("#manifest");
const resultsCard = $("#results-card");
let auth;
let currentUser;

const demoManifest = {
  title: "Sample weekly market review",
  symbol: "DEMO",
  description: "Sample rendering job using illustrative data.",
  tags: ["market analysis", "education"],
  upload_to_youtube: false,
  candles: [
    { timestamp: "2026-01-01", open: 100, high: 104, low: 98, close: 102 },
    { timestamp: "2026-01-02", open: 102, high: 105, low: 100, close: 103 },
    { timestamp: "2026-01-03", open: 103, high: 106, low: 101, close: 105 },
    { timestamp: "2026-01-04", open: 105, high: 107, low: 102, close: 104 },
    { timestamp: "2026-01-05", open: 104, high: 108, low: 103, close: 107 },
  ],
};

function setStatus(message, kind = "info") {
  status.textContent = message;
  status.dataset.kind = kind;
}

async function apiRequest(path, options = {}) {
  if (!currentUser) {
    throw new Error("Sign in with your allowed Google account first.");
  }
  const token = await currentUser.getIdToken();
  const response = await fetch(path, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || `Request failed (${response.status})`);
  }
  return payload;
}

function showResults(payload) {
  const results = $("#results");
  results.replaceChildren();
  for (const [aspect, video] of Object.entries(payload.videos || {})) {
    const item = document.createElement("article");
    item.className = "result-item";
    const heading = document.createElement("h3");
    heading.textContent = aspect === "short" ? "Vertical Short (9:16)" : "Landscape video (16:9)";
    item.append(heading);

    const storage = document.createElement("p");
    storage.textContent = `Cloud Storage: ${video.storage_uri}`;
    item.append(storage);

    if (video.youtube_url) {
      const link = document.createElement("a");
      link.href = video.youtube_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open private YouTube draft";
      item.append(link);
      const privacy = document.createElement("p");
      privacy.textContent = "Private — review it in YouTube Studio before publishing.";
      item.append(privacy);
    } else {
      const note = document.createElement("p");
      note.textContent = "Not uploaded to YouTube.";
      item.append(note);
    }
    results.append(item);
  }
  resultsCard.hidden = false;
}

$("#load-sample").addEventListener("click", () => {
  manifestInput.value = JSON.stringify(demoManifest, null, 2);
  $("#youtube-upload").checked = false;
  setStatus("Sample data loaded. Replace it with your reviewed market data.");
});

$("#manifest-file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  if (!file) return;
  try {
    manifestInput.value = await file.text();
    setStatus(`Loaded ${file.name}. Check the data before creating a job.`);
  } catch {
    setStatus("Could not read that file.", "error");
  }
});

signInButton.addEventListener("click", async () => {
  if (!auth) return;
  try {
    await signInWithRedirect(auth, new GoogleAuthProvider());
  } catch (error) {
    setStatus(error.message || "Google sign-in failed.", "error");
  }
});

signOutButton.addEventListener("click", async () => {
  if (auth) await signOut(auth);
});

createButton.addEventListener("click", async () => {
  createButton.disabled = true;
  resultsCard.hidden = true;
  setStatus("Creating both video formats. Keep this page open while the job runs.");
  try {
    const manifest = JSON.parse(manifestInput.value);
    manifest.upload_to_youtube = $("#youtube-upload").checked;
    const result = await apiRequest("/jobs/render", {
      method: "POST",
      body: JSON.stringify(manifest),
    });
    showResults(result);
    setStatus("Video job finished. YouTube uploads, if requested, are private.", "success");
  } catch (error) {
    setStatus(error.message || "The video job failed.", "error");
  } finally {
    createButton.disabled = !currentUser;
  }
});

try {
  const response = await fetch("/api/config");
  const configResponse = await response.json();
  if (!response.ok) throw new Error(configResponse.detail || "Sign-in is not configured.");
  auth = getAuth(initializeApp(configResponse.firebase));
  onAuthStateChanged(auth, async (user) => {
    currentUser = user;
    signInButton.hidden = Boolean(user);
    signOutButton.hidden = !user;
    createButton.disabled = !user;
    if (!user) {
      $("#account-label").textContent = "Not signed in";
      setStatus("Sign in with your allowed Google account to start.");
      return;
    }
    $("#account-label").textContent = user.email || "Signed in";
    try {
      const profile = await apiRequest("/api/me");
      $("#account-label").textContent = profile.email;
      setStatus("Signed in. Choose a market manifest to create video drafts.");
    } catch (error) {
      await signOut(auth);
      setStatus(error.message, "error");
    }
  });
} catch (error) {
  signInButton.disabled = true;
  setStatus(error.message || "Could not load sign-in configuration.", "error");
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/service-worker.js").catch(() => {
    setStatus("App works online; offline install features could not be enabled.", "error");
  });
}
