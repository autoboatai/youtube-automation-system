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
const runTrendsButton = $("#run-trends");
const manifestInput = $("#manifest");
const resultsCard = $("#results-card");
let auth;
let currentUser;
let automationEnabled = false;
let nextVideoPageToken = null;
let nextCommentPageToken = null;
let activeCommentsVideo = null;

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

function setTrendStatus(message, kind = "info") {
  const trendStatus = $("#trend-status");
  trendStatus.textContent = message;
  trendStatus.dataset.kind = kind;
}

function setChannelStatus(message, kind = "info") {
  const channelStatus = $("#channel-status");
  channelStatus.textContent = message;
  channelStatus.dataset.kind = kind;
}

function trendPrivacySummary(result) {
  const videos = Object.values(result.videos || {});
  const publicCount = videos.filter((video) => video.privacy_status === "public").length;
  if (publicCount === videos.length && videos.length > 0) {
    return `Done: ${result.topic}. Both videos are public.`;
  }
  if (publicCount > 0) {
    return `Done: ${result.topic}. ${publicCount} video is public; remaining video(s) are still unlisted.`;
  }
  if (result.videos?.long?.publish_at) {
    return `Done: ${result.topic}. Videos are unlisted now and scheduled to become public after 24 hours.`;
  }
  return `Done: ${result.topic}. Videos are unlisted; automatic public transition is disabled.`;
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
    heading.textContent = aspect === "short"
      ? "Vertical Short (9:16)"
      : aspect === "long"
        ? "Long video (16:9)"
        : aspect;
    item.append(heading);

    if (video.storage_uri) {
      const storage = document.createElement("p");
      storage.textContent = `Cloud Storage: ${video.storage_uri}`;
      item.append(storage);
    }

    if (video.youtube_url) {
      const link = document.createElement("a");
      link.href = video.youtube_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = video.privacy_status === "public"
        ? "Open public YouTube video"
        : video.privacy_status === "unlisted"
          ? "Open unlisted YouTube video"
          : "Open private YouTube draft";
      item.append(link);
      const privacy = document.createElement("p");
      if (video.privacy_status === "public") {
        privacy.textContent = "Public on YouTube.";
      } else if (video.privacy_status === "unlisted" && video.publish_at) {
        privacy.textContent =
          `Unlisted now; scheduled to become public ${new Date(video.publish_at).toLocaleString()}.`;
      } else if (video.privacy_status === "unlisted") {
        privacy.textContent = "Unlisted; automatic public transition is disabled.";
      } else {
        privacy.textContent = "Private — only your channel can view it.";
      }
      item.append(privacy);
    } else {
      const note = document.createElement("p");
      note.textContent = "Not uploaded to YouTube.";
      item.append(note);
    }
    results.append(item);
  }
  if (payload.source_trends?.length) {
    const sources = document.createElement("article");
    sources.className = "result-item";
    const heading = document.createElement("h3");
    heading.textContent = "Trend signals used";
    sources.append(heading);
    for (const trend of payload.source_trends) {
      const link = document.createElement("a");
      link.href = trend.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `${trend.title} — ${Number(trend.views).toLocaleString()} views`;
      const row = document.createElement("p");
      row.append(link);
      sources.append(row);
    }
    results.append(sources);
  }
  if (payload.generated_script) {
    const details = document.createElement("details");
    details.className = "result-item";
    const summary = document.createElement("summary");
    summary.textContent = "View generated titles and scripts";
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(payload.generated_script, null, 2);
    details.append(summary, pre);
    results.append(details);
  }
  resultsCard.hidden = false;
}

function makeButton(label, className, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `button button-secondary ${className || ""}`.trim();
  button.textContent = label;
  button.addEventListener("click", onClick);
  return button;
}

function showChannelSummary(channel) {
  const summary = $("#channel-summary");
  summary.replaceChildren();
  const subscribers = channel.statistics?.hiddenSubscriberCount
    ? "Hidden"
    : Number(channel.statistics?.subscriberCount || 0).toLocaleString();
  const details = [
    [channel.title || "YouTube channel", "Connected channel"],
    [subscribers, "Subscribers"],
    [Number(channel.statistics?.videoCount || 0).toLocaleString(), "Videos"],
    [Number(channel.statistics?.viewCount || 0).toLocaleString(), "Lifetime views"],
  ];
  for (const [value, label] of details) {
    const item = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = value;
    const caption = document.createElement("span");
    caption.textContent = label;
    item.append(strong, caption);
    summary.append(item);
  }
  summary.hidden = false;
  $("#channel-controls").hidden = false;
  $("#connect-channel").textContent = "Reconnect channel";
}

function renderChannelVideos(videos, append = false) {
  const container = $("#channel-videos");
  if (!append) container.replaceChildren();
  for (const video of videos) {
    const card = document.createElement("article");
    card.className = "video-editor";
    const header = document.createElement("div");
    header.className = "video-heading";
    if (video.thumbnail_url) {
      const thumbnail = document.createElement("img");
      thumbnail.src = video.thumbnail_url;
      thumbnail.alt = "";
      thumbnail.loading = "lazy";
      header.append(thumbnail);
    }
    const heading = document.createElement("a");
    heading.href = `https://youtu.be/${encodeURIComponent(video.id)}`;
    heading.target = "_blank";
    heading.rel = "noopener noreferrer";
    heading.textContent = video.title || "Untitled video";
    header.append(heading);

    const stats = document.createElement("small");
    stats.textContent =
      `${Number(video.view_count || 0).toLocaleString()} views · ` +
      `${Number(video.like_count || 0).toLocaleString()} likes · ` +
      `${video.privacy_status || "unknown"} · ${video.duration || ""}`;

    const title = document.createElement("input");
    title.setAttribute("aria-label", "Video title");
    title.maxLength = 100;
    title.value = video.title || "";

    const description = document.createElement("textarea");
    description.setAttribute("aria-label", "Video description");
    description.maxLength = 5000;
    description.value = video.description || "";

    const tags = document.createElement("input");
    tags.setAttribute("aria-label", "Comma-separated video tags");
    tags.value = (video.tags || []).join(", ");
    tags.placeholder = "Comma-separated tags";

    const privacy = document.createElement("select");
    privacy.setAttribute("aria-label", "Video visibility");
    for (const value of ["private", "unlisted", "public"]) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value[0].toUpperCase() + value.slice(1);
      option.selected = value === video.privacy_status;
      privacy.append(option);
    }

    const actions = document.createElement("div");
    actions.className = "channel-actions";
    const save = makeButton("Save video changes", "", async () => {
      save.disabled = true;
      try {
        await apiRequest(`/api/channel/videos/${encodeURIComponent(video.id)}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: title.value,
            description: description.value,
            tags: tags.value.split(",").map((tag) => tag.trim()).filter(Boolean),
            privacy_status: privacy.value,
          }),
        });
        setChannelStatus("Video changes saved.", "success");
        await refreshChannelVideos();
      } catch (error) {
        setChannelStatus(error.message || "Could not update video.", "error");
      } finally {
        save.disabled = false;
      }
    });
    const comments = makeButton("Comments", "", async () => {
      await loadVideoComments(video.id, video.title);
    });
    const remove = makeButton("Delete video", "danger-button", async () => {
      if (!window.confirm(`Permanently delete "${video.title}" from YouTube? This cannot be undone.`)) {
        return;
      }
      remove.disabled = true;
      try {
        await apiRequest(`/api/channel/videos/${encodeURIComponent(video.id)}`, {
          method: "DELETE",
        });
        card.remove();
        setChannelStatus("Video deleted from YouTube.", "success");
      } catch (error) {
        setChannelStatus(error.message || "Could not delete video.", "error");
      } finally {
        remove.disabled = false;
      }
    });
    actions.append(save, comments, remove);
    card.append(header, stats, title, description, tags, privacy, actions);
    container.append(card);
  }
}

async function refreshChannelVideos(pageToken = null, append = false) {
  const query = new URLSearchParams({ max_results: "25" });
  if (pageToken) query.set("page_token", pageToken);
  const response = await apiRequest(`/api/channel/videos?${query}`);
  renderChannelVideos(response.videos || [], append);
  nextVideoPageToken = response.next_page_token || null;
  $("#more-videos").hidden = !nextVideoPageToken;
}

async function loadChannelAnalytics() {
  const days = $("#analytics-days").value;
  const response = await apiRequest(
    `/api/channel/analytics?days=${encodeURIComponent(days)}`,
  );
  const headers = (response.column_headers || []).map((header) => header.name);
  const totals = new Map();
  for (const row of response.rows || []) {
    row.forEach((value, index) => {
      const name = headers[index];
      if (name && name !== "day" && Number.isFinite(Number(value))) {
        totals.set(name, (totals.get(name) || 0) + Number(value));
      }
    });
  }
  const labels = {
    views: "Views",
    estimatedMinutesWatched: "Watch minutes",
    subscribersGained: "Subscribers gained",
    subscribersLost: "Subscribers lost",
  };
  const results = $("#analytics-results");
  results.replaceChildren();
  for (const [name, label] of Object.entries(labels)) {
    const card = document.createElement("div");
    const value = document.createElement("strong");
    value.textContent = Math.round(totals.get(name) || 0).toLocaleString();
    const caption = document.createElement("span");
    caption.textContent = label;
    card.append(value, caption);
    results.append(card);
  }
  setChannelStatus(`Analytics loaded for the last ${days} days.`, "success");
}

function commentModerationActions(videoId, title, commentId) {
  const actions = document.createElement("div");
  actions.className = "comment-actions";
  for (const [action, label, successMessage] of [
    ["published", "Approve", "Comment approved."],
    ["heldForReview", "Hold", "Comment held for review."],
    ["rejected", "Reject", "Comment rejected."],
  ]) {
    const button = makeButton(label, "", async () => {
      if (!window.confirm(`${label} this comment?`)) return;
      button.disabled = true;
      try {
        await apiRequest(
          `/api/channel/comments/${encodeURIComponent(commentId)}/moderation`,
          { method: "POST", body: JSON.stringify({ action }) },
        );
        await loadVideoComments(videoId, title);
        setChannelStatus(successMessage, "success");
      } catch (error) {
        setChannelStatus(error.message || "Could not moderate comment.", "error");
      } finally {
        button.disabled = false;
      }
    });
    actions.append(button);
  }
  return actions;
}

async function loadVideoComments(videoId, title, pageToken = null, append = false) {
  const section = $("#channel-comments");
  const list = $("#channel-comment-list");
  section.hidden = false;
  if (!append) {
    list.replaceChildren();
    nextCommentPageToken = null;
    $("#more-comments").hidden = true;
  }
  $("#comments-heading").textContent = `Comments: ${title}`;
  setChannelStatus("Loading video comments…");
  try {
    const query = new URLSearchParams();
    if (pageToken) query.set("page_token", pageToken);
    const response = await apiRequest(
      `/api/channel/videos/${encodeURIComponent(videoId)}/comments?${query}`,
    );
    activeCommentsVideo = { videoId, title };
    if (!(response.comments || []).length && !append) {
      list.textContent = "No comments were returned for this video.";
    }
    for (const comment of response.comments || []) {
      const card = document.createElement("article");
      card.className = "channel-comment";
      const author = document.createElement("strong");
      author.textContent = comment.author || "YouTube user";
      const text = document.createElement("p");
      text.textContent = comment.text || "";
      const metadata = document.createElement("small");
      metadata.textContent =
        `${comment.published_at || ""} · ` +
        `${Number(comment.like_count || 0).toLocaleString()} likes · ` +
        `${comment.total_reply_count || 0} replies`;
      const replyText = document.createElement("textarea");
      replyText.className = "comment-reply";
      replyText.setAttribute("aria-label", "Reply to comment");
      replyText.maxLength = 10000;
      replyText.placeholder = "Write a reply as the channel";
      const actions = document.createElement("div");
      actions.className = "comment-actions";
      const reply = makeButton("Reply", "", async () => {
        if (!replyText.value.trim()) return;
        reply.disabled = true;
        try {
          await apiRequest(
            `/api/channel/comments/${encodeURIComponent(comment.id)}/reply`,
            { method: "POST", body: JSON.stringify({ text: replyText.value }) },
          );
          replyText.value = "";
          await loadVideoComments(videoId, title);
          setChannelStatus("Reply posted.", "success");
        } catch (error) {
          setChannelStatus(error.message || "Could not post reply.", "error");
        } finally {
          reply.disabled = false;
        }
      });
      actions.append(
        reply,
        ...commentModerationActions(videoId, title, comment.id).childNodes,
      );
      card.append(author, text, metadata, replyText, actions);
      for (const commentReply of comment.replies || []) {
        const replyCard = document.createElement("article");
        replyCard.className = "channel-comment channel-comment-reply";
        const replyAuthor = document.createElement("strong");
        replyAuthor.textContent = commentReply.author || "YouTube user";
        const replyContent = document.createElement("p");
        replyContent.textContent = commentReply.text || "";
        const replyDate = document.createElement("small");
        replyDate.textContent = commentReply.published_at || "";
        replyCard.append(
          replyAuthor,
          replyContent,
          replyDate,
          commentModerationActions(videoId, title, commentReply.id),
        );
        card.append(replyCard);
      }
      list.append(card);
    }
    nextCommentPageToken = response.next_page_token || null;
    $("#more-comments").hidden = !nextCommentPageToken;
    setChannelStatus("Comments loaded.", "success");
  } catch (error) {
    list.textContent = error.message || "Could not load video comments.";
    setChannelStatus(error.message || "Could not load video comments.", "error");
  }
}

async function loadChannelManagement() {
  setChannelStatus("Checking the connected YouTube channel…");
  try {
    const channel = await apiRequest("/api/channel");
    showChannelSummary(channel);
    await refreshChannelVideos();
    try {
      await loadChannelAnalytics();
    } catch (error) {
      setChannelStatus(
        `Channel connected. Analytics unavailable: ${error.message}`,
        "error",
      );
    }
  } catch (error) {
    $("#channel-summary").hidden = true;
    $("#channel-controls").hidden = true;
    setChannelStatus(
      `${error.message} Connect the channel owner account or check OAuth scopes and API setup.`,
      "error",
    );
  }
}

$("#connect-channel").addEventListener("click", async () => {
  const button = $("#connect-channel");
  button.disabled = true;
  try {
    const response = await apiRequest("/api/channel/connect");
    window.location.assign(response.authorization_url);
  } catch (error) {
    setChannelStatus(error.message || "Could not start YouTube connection.", "error");
    button.disabled = !currentUser;
  }
});

$("#load-analytics").addEventListener("click", async () => {
  try {
    await loadChannelAnalytics();
  } catch (error) {
    setChannelStatus(error.message || "Could not load analytics.", "error");
  }
});

$("#refresh-videos").addEventListener("click", async () => {
  try {
    await refreshChannelVideos();
    setChannelStatus("Channel videos refreshed.", "success");
  } catch (error) {
    setChannelStatus(error.message || "Could not load channel videos.", "error");
  }
});

$("#more-videos").addEventListener("click", async () => {
  if (!nextVideoPageToken) return;
  try {
    await refreshChannelVideos(nextVideoPageToken, true);
  } catch (error) {
    setChannelStatus(error.message || "Could not load more videos.", "error");
  }
});

$("#more-comments").addEventListener("click", async () => {
  if (!nextCommentPageToken || !activeCommentsVideo) return;
  await loadVideoComments(
    activeCommentsVideo.videoId,
    activeCommentsVideo.title,
    nextCommentPageToken,
    true,
  );
});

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

runTrendsButton.addEventListener("click", async () => {
  runTrendsButton.disabled = true;
  resultsCard.hidden = true;
  setTrendStatus("Starting the public trend scan, script generation, narration and uploads. This can take a while.", "info");
  try {
    const region = $("#trend-region").value.trim().toUpperCase();
    if (!/^[A-Z]{2}$/.test(region)) {
      throw new Error("Enter a two-letter country code such as IN or US.");
    }
    const category = $("#trend-category").value.trim();
    const result = await apiRequest("/api/trending/run", {
      method: "POST",
      body: JSON.stringify({
        language: $("#trend-language").value,
        region_code: region,
        ...(category ? { category_id: category } : {}),
      }),
    });
    showResults(result);
    setTrendStatus(trendPrivacySummary(result), "success");
  } catch (error) {
    setTrendStatus(error.message || "Trend automation failed.", "error");
  } finally {
    runTrendsButton.disabled = !currentUser || !automationEnabled;
  }
});

try {
  const response = await fetch("/api/config");
  const configResponse = await response.json();
  if (!response.ok) throw new Error(configResponse.detail || "Sign-in is not configured.");
  automationEnabled = configResponse.automation?.automation_enabled === true;
  $("#publish-mode").textContent = automationEnabled
    ? configResponse.automation?.public_auto_publish_enabled
      ? "Unlisted → public after 24h"
      : "Unlisted; no auto-publication"
    : "Automation not configured";
  $("#publish-mode").dataset.enabled = String(
    configResponse.automation?.public_auto_publish_enabled === true,
  );
  $("#trend-region").value = configResponse.automation?.default_region || "IN";
  $("#trend-language").value = configResponse.automation?.default_language || "en";
  if (!automationEnabled) {
    setTrendStatus(
      "Configure Gemini, YouTube OAuth, and AUTO_PUBLISH_ENABLED=true to enable this workflow.",
    );
  }
  auth = getAuth(initializeApp(configResponse.firebase));
  onAuthStateChanged(auth, async (user) => {
    currentUser = user;
    signInButton.hidden = Boolean(user);
    signOutButton.hidden = !user;
    createButton.disabled = !user;
    runTrendsButton.disabled = !user || !automationEnabled;
    $("#connect-channel").disabled = !user;
    if (!user) {
      $("#channel-summary").hidden = true;
      $("#channel-controls").hidden = true;
      $("#channel-comments").hidden = true;
    }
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
      const connectionState = new URLSearchParams(window.location.search)
        .get("channel_connected");
      if (connectionState) {
        history.replaceState({}, "", window.location.pathname);
        if (connectionState === "success") {
          setChannelStatus("YouTube channel connected successfully.", "success");
        } else {
          setChannelStatus("YouTube channel connection was not completed.", "error");
        }
      }
      await loadChannelManagement();
      if (!automationEnabled) {
        setTrendStatus(
          "Enable AUTO_PUBLISH_ENABLED in Google Cloud to create unlisted videos.",
        );
      } else {
        try {
          const latest = await apiRequest("/api/trending/latest");
          showResults(latest);
          setTrendStatus(trendPrivacySummary(latest), "success");
        } catch (error) {
          if (error.message.includes("No completed trend run today")) {
            setTrendStatus("No trend run has completed today.");
          } else {
            setTrendStatus(error.message, "error");
          }
        }
      }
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
