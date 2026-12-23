"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowRight,
  Camera,
  Check,
  ChevronRight,
  Download,
  Images,
  Leaf,
  LoaderCircle,
  LockKeyhole,
  MapPin,
  Mountain,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
  PlayCircle,
} from "lucide-react";
import {
  api,
  compressedReference,
  privateUrl,
  timestamp,
  upload,
} from "./trip-api";

type Media = {
  id: string;
  title: string;
  caption?: string;
  filename: string;
  kind: "photo" | "video";
  preview_url: string;
  original_url?: string;
  playback_url?: string;
  download_url: string;
  timestamps: number[];
  duration_seconds?: number;
  byte_size?: number;
  mime_type?: string;
};
type Progress = {
  status: string;
  completed: number;
  total: number;
  message?: string;
};
type Results = {
  album_complete?: boolean;
  indexed_media_count?: number;
  id: string;
  mode: "mock" | "real";
  status?: string;
  items: Media[];
  total?: number;
  photos?: number;
  videos?: number;
  next_offset?: number | null;
  progress?: Progress;
  message?: string;
  participant?: string;
};
type Export = {
  id: string;
  status: string;
  kind?: string;
  download_url?: string;
  progress?: Progress;
};
type History = { id: string; created_at: string; status: string };
type Album = {
  by_kind?: Record<"photo" | "video", { total: number; ready: number }>;
  scan_complete?: boolean;
  total: number;
  ready: number;
  failed: number;
  syncing: boolean;
  indexing: number;
  consent_enabled: boolean;
};

async function loadResults(id: string): Promise<Results> {
  const first: Results = await (await api(`/searches/${id}`)).json();
  if (first.status && first.status !== "ready") return first;
  let next = first.next_offset;
  while (next !== null && next !== undefined) {
    const page: Results = await (
      await api(`/searches/${id}?offset=${next}`)
    ).json();
    first.items.push(...page.items);
    if (
      page.next_offset !== null &&
      page.next_offset !== undefined &&
      page.next_offset <= next
    )
      throw new Error(
        "The gallery changed while loading. Please search again.",
      );
    next = page.next_offset;
  }
  return first;
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function MemorySearch() {
  const [demo, setDemo] = useState(false);
  const [tripTitle, setTripTitle] = useState("Trip Memories");
  const [privacyContact, setPrivacyContact] = useState(
    "Contact the trip administrator to withdraw enrollment consent.",
  );
  const [history, setHistory] = useState<History[]>([]);
  const [exportJob, setExportJob] = useState<Export | null>(null);
  const [filter, setFilter] = useState<"all" | "photo" | "video">("all");
  const [uploadPercent, setUploadPercent] = useState<number | null>(null);
  const [videoAt, setVideoAt] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [unlocked, setUnlocked] = useState(false);
  const [checking, setChecking] = useState(true);
  const [openAccess, setOpenAccess] = useState(true);
  const [direct, setDirect] = useState(true);
  const [publicSource, setPublicSource] = useState(false);
  const [album, setAlbum] = useState<Album | null>(null);
  const [code, setCode] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [previews, setPreviews] = useState<string[]>([]);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setErrorText] = useState("");
  const [errorStatus, setErrorStatus] = useState<number>();
  const [setupMessage, setSetupMessage] = useState("");
  const [results, setResults] = useState<Results | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [viewing, setViewing] = useState<Media | null>(null);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const searchRef = useRef<HTMLElement>(null);
  const resultRef = useRef<HTMLElement>(null);
  const privacyDialog = useRef<HTMLDialogElement>(null);
  const viewerDialog = useRef<HTMLDialogElement>(null);

  function setError(message: string, status?: number) {
    setErrorText(message);
    setErrorStatus(status);
  }

  function reportError(failure: unknown) {
    const error = failure as Error & { status?: number };
    setError(error.message, error.status);
  }

  useEffect(() => {
    let mounted = true;
    async function connect() {
      const data = await (await api("/info")).json();
      if (mounted) {
        if (data.title) setTripTitle(data.title);
        if (data.privacy_contact) setPrivacyContact(data.privacy_contact);
        setOpenAccess(Boolean(data.open_access));
        setDirect(data.recognition_mode === "direct");
        setPublicSource(data.source_visibility === "public_link");
      }
      let response;
      try {
        response = await api("/session");
      } catch (failure) {
        if (
          !(failure as { status?: number }).status ||
          (failure as { status?: number }).status !== 401 ||
          !data.open_access
        )
          throw failure;
        await api("/session", { method: "POST" });
        response = await api("/session");
      }
      const session = await response.json();
      if (!mounted) return;
      setUnlocked(true);
      setDemo(session.mode === "mock");
      setSetupMessage(session.search_setup_message || "");
      setAlbum(session.album || null);
      if (session.mode === "real") {
        const previous = await (await api("/searches")).json();
        if (!mounted) return;
        setHistory(previous.items);
        if (previous.items.length)
          setResults(await loadResults(previous.items[0].id));
      }
    }
    connect()
      .catch((failure) => {
        if (mounted && failure.status !== 401) reportError(failure);
      })
      .finally(() => {
        if (mounted) setChecking(false);
      });
    return () => {
      mounted = false;
    };
  }, []);
  useEffect(() => {
    if (!unlocked || !direct) return;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const session = await (await api("/session")).json();
        if (!stopped) setAlbum(session.album || null);
      } catch (failure) {
        if (!stopped) reportError(failure);
      }
    }, 5000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [unlocked, direct]);
  useEffect(() => {
    if (results?.status === "failed")
      setError(
        results.message ||
          "The search failed. Please try another clear reference.",
      );
  }, [results?.id, results?.status, results?.message]);
  useEffect(() => {
    if (!results || results.status !== "pending") return;
    let stopped = false;
    const poll = async () => {
      try {
        const found = await loadResults(results.id);
        if (!stopped) {
          setResults(found);
          if (found.status === "failed")
            setError(
              found.message ||
                "Recognition failed. Try another clear reference.",
            );
        }
      } catch (failure) {
        if (!stopped) {
          reportError(failure);
          setResults(null);
        }
      }
    };
    const timer = setInterval(poll, 2000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [results?.id, results?.status]);
  useEffect(() => {
    if (
      !exportJob ||
      !["pending", "running"].includes(exportJob.status) ||
      !results
    )
      return;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const updated: Export = await (
          await api(`/searches/${results.id}/downloads/${exportJob.id}`)
        ).json();
        if (!stopped) {
          setExportJob(updated);
          if (updated.status === "failed")
            setError(
              updated.progress?.message ||
                "Export failed. Please try a smaller selection.",
            );
        }
      } catch (failure) {
        if (!stopped) {
          reportError(failure);
          setExportJob(null);
        }
      }
    }, 2000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [exportJob?.id, exportJob?.status, results?.id]);
  useEffect(() => {
    if (videoRef.current && videoRef.current.readyState > 0)
      videoRef.current.currentTime = videoAt / 1000;
  }, [videoAt, viewing?.id]);
  useEffect(() => {
    const urls = files.map((file) => URL.createObjectURL(file));
    setPreviews(urls);
    return () => urls.forEach((url) => URL.revokeObjectURL(url));
  }, [files]);
  useEffect(() => {
    if (privacyOpen) privacyDialog.current?.showModal();
    else privacyDialog.current?.close();
  }, [privacyOpen]);
  useEffect(() => {
    if (viewing) viewerDialog.current?.showModal();
    else viewerDialog.current?.close();
  }, [viewing]);

  function chooseFiles(incoming: FileList | null) {
    if (!incoming?.length) return;
    const next = direct
      ? Array.from(incoming)
      : [...files, ...Array.from(incoming)];
    if (direct && next.length !== 1) {
      setError("Choose one clear selfie with only your face.");
      return;
    }
    if (next.length > 3) {
      setError("Choose up to three reference photos.");
      return;
    }
    if (next.some((file) => file.size > 64 * 1024 * 1024)) {
      setError("Choose a phone photo smaller than 64 MB.");
      return;
    }
    if (
      next.some(
        (file) =>
          ![
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/heic",
            "image/heif",
          ].includes(file.type),
      )
    ) {
      setError("Choose JPEG, PNG, or WebP photos.");
      return;
    }
    setFiles(next);
    setError("");
    setNotice("");
  }

  async function unlock(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const access = await (
        await api("/access", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code }),
        })
      ).json();
      setDemo(access.mode === "mock");
      if (access.mode === "real") {
        const session = await (await api("/session")).json();
        setSetupMessage(session.search_setup_message || "");
        setHistory((await (await api("/searches")).json()).items);
      } else setSetupMessage("");
      setUnlocked(true);
      setCode("");
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function checkSetup() {
    setBusy(true);
    setError("");
    try {
      const session = await (await api("/session")).json();
      setSetupMessage(session.search_setup_message || "");
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function search(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    setResults(null);
    setSelected(new Set());
    try {
      const prepared = demo
        ? files
        : await Promise.all(files.map(compressedReference));
      const created = await upload(prepared, consent, setUploadPercent);
      setUploadPercent(null);
      const found = await loadResults(created.id);
      setResults(found);
      setExportJob(null);
      if (!demo) setHistory((await (await api("/searches")).json()).items);
      setFiles([]);
      setConsent(false);
      setTimeout(
        () =>
          resultRef.current?.scrollIntoView({
            behavior: "smooth",
            block: "start",
          }),
        100,
      );
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function download(ids: string[] | null, clipStart?: number) {
    if (!results || (ids && !ids.length)) return;
    setBusy(true);
    setError("");
    try {
      const response = await api(`/searches/${results.id}/downloads`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(ids ? { media_ids: ids } : {}),
          ...(clipStart !== undefined
            ? { kind: "clip", start_ms: clipStart }
            : {}),
        }),
      });
      if (response.headers.get("content-type")?.includes("application/zip")) {
        saveBlob(await response.blob(), "trip-memories-demo.zip");
        setNotice("Your demo ZIP is ready. These are synthetic illustrations.");
      } else setExportJob(await response.json());
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function forget() {
    setBusy(true);
    setError("");
    try {
      await api("/session", { method: "DELETE" });
      setUnlocked(false);
      setFiles([]);
      setResults(null);
      setSelected(new Set());
      setConsent(false);
      setViewing(null);
      setHistory([]);
      setExportJob(null);
      setPrivacyOpen(false);
      setNotice(
        demo
          ? "Your session and search records have been deleted. No selfies or face data were stored."
          : "Your session and search records have been deleted. Temporary uploads and exports are queued for removal.",
      );
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  const scrollToSearch = () =>
    searchRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });

  const photoCount =
    results?.photos ??
    results?.items.filter((item) => item.kind === "photo").length ??
    0;
  const videoCount =
    results?.videos ??
    results?.items.filter((item) => item.kind === "video").length ??
    0;
  const pending = results?.status === "pending";
  const exporting =
    !!exportJob && ["pending", "running"].includes(exportJob.status);
  const shown =
    results?.items.filter((item) => filter === "all" || item.kind === filter) ??
    [];
  const viewingPreview =
    viewing?.kind === "photo" &&
    !!viewing.mime_type &&
    ![
      "image/jpeg",
      "image/png",
      "image/webp",
      "image/gif",
      "image/avif",
    ].includes(viewing.mime_type);
  const openMedia = (item: Media, position?: number) => {
    setVideoAt(position ?? item.timestamps[0] ?? 0);
    setViewing(item);
  };
  return (
    <>
      <header className="site-header">
        <a className="brand" href="#">
          <span className="brand-mark">
            <Mountain size={22} strokeWidth={1.5} />
          </span>
          trip memories<span className="brand-dot">.</span>
        </a>
        <nav aria-label="Main navigation">
          <a href="#how-it-works">How it works</a>
          <button onClick={() => setPrivacyOpen(true)}>Your privacy</button>
        </nav>
        <span className="private-pill">
          <LockKeyhole size={12} />{" "}
          {openAccess ? "No signup needed" : "Just our circle"}
        </span>
      </header>

      <main>
        <section className="hero">
          <div className="hero-copy">
            <p className="eyebrow">
              <span /> EIGHT FRIENDS. ONE UNFORGETTABLE TRIP.
            </p>
            <h1>
              Good times.
              <br />
              Great company.
              <br />
              <em>Your memories.</em>
            </h1>
            <p className="hero-description">
              The detours, the golden hours, the “one more photo.”
              <br className="desktop-break" /> Find the moments you were part
              of, all in one place.
            </p>
            <button className="primary-button" onClick={scrollToSearch}>
              Find my memories <ArrowRight size={17} />
            </button>
            <div className="hero-note">
              <span className="friend-dots">
                <i>A</i>
                <i>J</i>
                <i>M</i>
                <i>+5</i>
              </span>
              <span>A little corner of the internet. Our trip, together.</span>
            </div>
          </div>
          <div
            className="hero-art"
            aria-label="Illustrated coastal landscape in a travel scrapbook"
          >
            <span className="art-grid" />
            <div className="postcard">
              <img
                src="/coast.svg"
                alt="Illustration of a sunlit coast, winding road, and distant mountains"
              />
              <div className="postcard-caption">
                <span>Somewhere we&apos;ll never forget.</span>
                <span>01 / 03</span>
              </div>
            </div>
            <div className="travel-stamp">
              <Mountain size={26} strokeWidth={1} />
              <span>COLLECT MOMENTS</span>
              <small>NOT THINGS</small>
            </div>
            <div className="little-note">
              wish we were
              <br />
              back here <span>↗</span>
            </div>
            <span className="art-coordinate">
              <MapPin size={12} /> A place. A time. Our people.
            </span>
          </div>
        </section>

        <div className="trip-strip">
          <span>
            <Images size={18} /> The whole trip, together
          </span>
          <span>
            <Sparkles size={18} /> A selfie finds your moments
          </span>
          <span>
            <Download size={18} /> Keep them in full quality
          </span>
          <span>
            <ShieldCheck size={18} />{" "}
            {publicSource ? "Consent for every search" : "Private by design"}
          </span>
        </div>

        <section className="search-section" ref={searchRef} id="find-memories">
          <div className="section-intro">
            <p className="eyebrow">YOUR PERSONAL REWIND</p>
            <h2>
              A familiar face.
              <br />
              <em>A thousand memories.</em>
            </h2>
            <p>
              Start with a clear photo of yourself. Find the original trip
              photographs and video moments you appear in.
            </p>
            <div className="demo-note">
              <Sparkles size={18} />
              <div>
                <strong>
                  {demo ? "You're exploring the first chapter." : tripTitle}
                </strong>
                <p>
                  {demo
                    ? "This is a working demo with illustrated results."
                    : "Memories for eight friends. Your selfie is used only for your consented search, then removed."}
                </p>
              </div>
            </div>
            <button className="text-link" onClick={() => setPrivacyOpen(true)}>
              <ShieldCheck size={15} /> Your face, your choice{" "}
              <ChevronRight size={14} />
            </button>
          </div>
          <div className="search-card">
            <div className="card-top">
              <span className="step-label">
                {unlocked ? "02 / FIND YOUR MOMENTS" : "01 / COME ON IN"}
              </span>
              <span className="demo-badge">
                {demo ? "DEMO" : openAccess ? "NO SIGNUP" : "PRIVATE"}
              </span>
            </div>
            {checking ? (
              <div className="loading-state">
                <LoaderCircle className="spin" /> Checking your private session…
              </div>
            ) : !unlocked && openAccess ? (
              <div>
                <h3>Find your moments.</h3>
                <p>No account or code needed.</p>
                <button
                  className="primary-button full"
                  onClick={() => window.location.reload()}
                >
                  Start a new search
                </button>
              </div>
            ) : !unlocked ? (
              <form onSubmit={unlock}>
                <span className="large-icon">
                  <LockKeyhole size={24} strokeWidth={1.4} />
                </span>
                <h3>For the people who were there.</h3>
                <p>
                  Enter the private code shared with our group.
                  <br />
                  No account. No password to remember.
                </p>
                <label className="field-label" htmlFor="access-code">
                  Trip access code
                </label>
                <input
                  id="access-code"
                  type="password"
                  autoComplete="off"
                  required
                  value={code}
                  maxLength={256}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="Our little secret"
                />
                <button className="primary-button full" disabled={busy}>
                  {busy ? (
                    <LoaderCircle size={17} className="spin" />
                  ) : (
                    <>
                      Open our album <ArrowRight size={16} />
                    </>
                  )}
                </button>
                <p className="card-footnote">
                  <LockKeyhole size={12} /> A temporary session. Nothing to sign
                  up for.
                </p>
              </form>
            ) : setupMessage ? (
              <div role="status">
                <span className="large-icon">
                  <Images size={24} strokeWidth={1.4} />
                </span>
                <h3>Search is being prepared.</h3>
                <p>{setupMessage}</p>
                <button
                  className="primary-button full"
                  onClick={checkSetup}
                  disabled={busy}
                >
                  {busy ? "Checking setup…" : "Check again"}
                </button>
                <p className="card-footnote">
                  You can add your photos when search is ready.
                </p>
              </div>
            ) : (
              <form onSubmit={search}>
                <h3>Let&apos;s start with you.</h3>
                <p>
                  {direct
                    ? "Upload one clear selfie."
                    : "Add up to three clear photos of yourself."}
                  <br />
                  Use a well-lit photo with only your face.
                </p>
                <label
                  className="upload-zone"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    chooseFiles(e.dataTransfer.files);
                  }}
                >
                  <input
                    aria-label="Upload reference photos"
                    type="file"
                    accept="image/jpeg,image/png,image/webp,image/heic,image/heif"
                    multiple={!direct}
                    onChange={(e) => {
                      chooseFiles(e.target.files);
                      e.target.value = "";
                    }}
                  />
                  <Upload size={25} strokeWidth={1.3} />
                  <strong>Drop a selfie here, or browse</strong>
                  <span>
                    JPEG, PNG, WebP · phone photos are resized before upload
                  </span>
                </label>
                <label className="camera-button">
                  <Camera size={16} /> Take a photo on mobile
                  <input
                    aria-label="Take a selfie"
                    type="file"
                    accept="image/*"
                    capture="user"
                    onChange={(e) => {
                      chooseFiles(e.target.files);
                      e.target.value = "";
                    }}
                  />
                </label>
                {previews.length > 0 && (
                  <div className="reference-previews">
                    {previews.map((url, i) => (
                      <div key={url}>
                        <img src={url} alt={`Reference photo ${i + 1}`} />
                        <button
                          type="button"
                          aria-label={`Remove reference ${i + 1}`}
                          onClick={() =>
                            setFiles(files.filter((_, index) => index !== i))
                          }
                        >
                          <X size={12} />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
                <label className="consent">
                  <input
                    type="checkbox"
                    checked={consent}
                    onChange={(e) => setConsent(e.target.checked)}
                    required
                  />
                  <span>
                    {demo
                      ? "I consent to using my photos for this private search. In this demo, they are discarded after validation and no face data is created."
                      : "I consent to face recognition using my photos for this private search. My uploads are encrypted for temporary processing and deleted afterwards. Search face vectors are not saved."}
                  </span>
                </label>
                <button
                  className="primary-button full"
                  disabled={
                    busy ||
                    !files.length ||
                    !consent ||
                    (direct &&
                      Boolean(album) &&
                      (!album?.ready || !album?.consent_enabled))
                  }
                >
                  {busy ? (
                    <>
                      <LoaderCircle size={17} className="spin" />{" "}
                      {uploadPercent === null
                        ? "Preparing your photos…"
                        : `Uploading ${uploadPercent}%`}
                    </>
                  ) : (
                    <>
                      {demo ? "Show demo memories" : "Find my photos & videos"}{" "}
                      <Sparkles size={16} />
                    </>
                  )}
                </button>
                <p className="card-footnote">
                  <ShieldCheck size={12} />{" "}
                  {demo
                    ? "Selfies stay out of storage. Always your choice."
                    : "Encrypted uploads. Temporary processing. Always your choice."}
                </p>
              </form>
            )}
          </div>
        </section>
        {direct &&
          album &&
          (album.scan_complete === false ||
            album.syncing ||
            album.indexing > 0 ||
            album.ready < album.total ||
            !album.consent_enabled) && (
            <div className="job-panel" role="status">
              <strong>
                {!album.consent_enabled
                  ? "Album face processing is paused."
                  : "Preparing the trip album"}
              </strong>
              <p>
                {album.ready} of {album.total} files ready
                {album.syncing ? " · discovering nested folders" : ""}
                {album.failed
                  ? ` · ${album.failed} files need another attempt`
                  : ""}
                .
              </p>
              {album.by_kind && (
                <p>
                  Photos: {album.by_kind.photo.ready} of{" "}
                  {album.by_kind.photo.total}
                  {" · "}Videos: {album.by_kind.video.ready} of{" "}
                  {album.by_kind.video.total}
                </p>
              )}
              <p>
                {album.ready
                  ? "You can search the ready files now. More matches may become available as preparation finishes; upload your selfie again to include them."
                  : "The first import takes time. This page updates automatically; selfie search opens as soon as the first files are ready."}
              </p>
            </div>
          )}
        {direct &&
          results?.status === "ready" &&
          results.album_complete === false && (
            <div className="job-panel" role="status">
              <p>
                This search covers the{" "}
                {results.indexed_media_count ?? "already prepared"} files ready
                at search time. Upload your selfie again after preparation
                finishes to include later files.
              </p>
            </div>
          )}
        {busy && uploadPercent !== null && (
          <div className="job-panel" aria-live="polite">
            <p>Uploading references · {uploadPercent}%</p>
            <progress
              aria-label="Selfie upload progress"
              value={uploadPercent}
              max={100}
            />
          </div>
        )}
        {pending && (
          <div className="job-panel" aria-live="polite">
            <LoaderCircle className="spin" size={20} />
            <h3>Finding your memories</h3>
            <p>
              {results.progress?.status === "running"
                ? "Recognizing your references"
                : "Your private search is queued"}
            </p>
            {!!results.progress?.total && (
              <>
                <progress
                  aria-label="Search processing progress"
                  value={results.progress.completed}
                  max={results.progress.total}
                />
                <p>
                  {results.progress.completed} of {results.progress.total}{" "}
                  references processed
                </p>
              </>
            )}
            <p>
              You can leave this page and return during your active session.
            </p>
          </div>
        )}
        {history.length > 0 && (
          <div className="history-panel">
            <label htmlFor="previous-search">
              Previous searches in this session
            </label>
            <select
              id="previous-search"
              value={results?.id ?? ""}
              onChange={async (event) => {
                setError("");
                try {
                  setResults(await loadResults(event.target.value));
                  setSelected(new Set());
                  setExportJob(null);
                } catch (failure) {
                  reportError(failure);
                }
              }}
            >
              <option value="" disabled>
                Choose a search
              </option>
              {history.map((row) => (
                <option key={row.id} value={row.id}>
                  {new Date(row.created_at).toLocaleTimeString()} · {row.status}
                </option>
              ))}
            </select>
          </div>
        )}
        {exportJob && (
          <div className="job-panel" aria-live="polite">
            <h3>
              {exportJob.kind === "clip" ? "Your video clip" : "Your download"}
            </h3>
            <p>
              {exportJob.status === "ready"
                ? "Ready to save"
                : exportJob.status === "expired"
                  ? "This download expired. Generate a new one."
                  : exportJob.status === "failed"
                    ? "This export could not finish."
                    : exportJob.progress?.status === "running"
                      ? "Preparing originals"
                      : "Waiting for an export worker"}
            </p>
            {exporting && !!exportJob.progress?.total && (
              <>
                <progress
                  aria-label="Export progress"
                  max={exportJob.progress.total}
                  value={exportJob.progress.completed}
                />
                <p>
                  {exportJob.progress.completed} of {exportJob.progress.total}{" "}
                  files processed
                </p>
              </>
            )}
            {exportJob.status === "ready" && exportJob.download_url && (
              <a
                className="primary-button"
                href={privateUrl(exportJob.download_url)}
                download
              >
                <Download size={16} /> Download ready file
              </a>
            )}
          </div>
        )}

        <div className="status-messages" aria-live="polite">
          {error && (
            <p className="error" role="alert">
              {error}{" "}
              {errorStatus === 401 && (
                <button
                  onClick={() => {
                    setUnlocked(false);
                    setResults(null);
                    setError("");
                    scrollToSearch();
                  }}
                >
                  {openAccess ? "Start a new search" : "Re-enter code"}
                </button>
              )}
            </p>
          )}
          {notice && <p className="notice">{notice}</p>}
        </div>

        {results && !pending && results.status !== "failed" && (
          <section
            className="results-section"
            ref={resultRef}
            aria-label="Search results"
          >
            <div className="results-heading">
              <div>
                <p className="eyebrow">YOUR TRIP, REMEMBERED</p>
                <h2>
                  {demo ? "Your demo memories" : "Your memories"}
                  <span className="result-count">
                    {results.total ?? results.items.length}
                  </span>
                </h2>
                <p>
                  {demo
                    ? "Synthetic illustrations, the same for every search. Full originals, never face crops."
                    : `${photoCount} ${photoCount === 1 ? "photograph" : "photographs"} · ${videoCount} ${videoCount === 1 ? "video" : "videos"} · Complete originals`}
                </p>
              </div>
              <button
                className="outline-button"
                disabled={busy || exporting || !results.items.length}
                onClick={() =>
                  download(demo ? results.items.map((item) => item.id) : null)
                }
              >
                <Download size={16} /> Download all
              </button>
            </div>
            {!results.items.length ? (
              <div className="empty-state">
                <Images size={30} />
                <h3>No matching memories yet</h3>
                <p>
                  Try a sharper, well-lit reference with only your face. If
                  indexing is still underway, ask the trip administrator when to
                  search again.
                </p>
                <button className="outline-button" onClick={scrollToSearch}>
                  Try another photo
                </button>
              </div>
            ) : (
              <>
                <div className="gallery-filters" aria-label="Filter memories">
                  {(["all", "photo", "video"] as const).map((kind) => (
                    <button
                      key={kind}
                      aria-pressed={filter === kind}
                      onClick={() => setFilter(kind)}
                    >
                      {kind === "all"
                        ? "All memories"
                        : kind === "photo"
                          ? "Photographs"
                          : "Videos"}
                    </button>
                  ))}
                </div>
                <div className="selection-bar">
                  <label>
                    <input
                      type="checkbox"
                      checked={
                        results.items.length > 0 &&
                        selected.size === results.items.length
                      }
                      onChange={(event) =>
                        setSelected(
                          new Set(
                            event.target.checked
                              ? results.items.map((item) => item.id)
                              : [],
                          ),
                        )
                      }
                    />{" "}
                    Select all
                  </label>
                  <span>{selected.size} selected</span>
                  <button
                    disabled={!selected.size || busy || exporting}
                    onClick={() => download([...selected])}
                  >
                    Download selected <ArrowDown size={14} />
                  </button>
                </div>
                <div className="selection-kinds">
                  <button
                    onClick={() =>
                      setSelected(
                        new Set(
                          results.items
                            .filter((item) => item.kind === "photo")
                            .map((item) => item.id),
                        ),
                      )
                    }
                  >
                    Select all photographs
                  </button>
                  <button
                    onClick={() =>
                      setSelected(
                        new Set(
                          results.items
                            .filter((item) => item.kind === "video")
                            .map((item) => item.id),
                        ),
                      )
                    }
                  >
                    Select all videos
                  </button>
                  <button onClick={() => setSelected(new Set())}>
                    Clear selection
                  </button>
                </div>
                <div className="media-grid">
                  {shown.map((item) => (
                    <article
                      className={`media-card ${selected.has(item.id) ? "is-selected" : ""}`}
                      key={item.id}
                    >
                      <div className="media-image">
                        <button
                          className="image-button"
                          aria-label={`View ${item.title}`}
                          onClick={() => openMedia(item)}
                        >
                          <img
                            loading="lazy"
                            src={privateUrl(item.preview_url)}
                            alt={item.title}
                          />
                          {item.kind === "video" && (
                            <PlayCircle className="video-play" size={42} />
                          )}
                        </button>
                        <label className="media-select">
                          <input
                            type="checkbox"
                            aria-label={`Select ${item.title}`}
                            checked={selected.has(item.id)}
                            onChange={(event) =>
                              setSelected((previous) => {
                                const next = new Set(previous);
                                if (event.target.checked) next.add(item.id);
                                else next.delete(item.id);
                                return next;
                              })
                            }
                          />
                          <Check size={14} />
                        </label>
                        <span className="image-tag">
                          {demo
                            ? "DEMO ORIGINAL"
                            : item.kind === "video"
                              ? `VIDEO · ${timestamp((item.duration_seconds ?? 0) * 1000)}`
                              : "ORIGINAL PHOTO"}
                        </span>
                      </div>
                      <div className="media-meta">
                        <div>
                          <h3 title={item.filename}>{item.title}</h3>
                          <p>
                            {item.caption ??
                              (item.kind === "video"
                                ? "Original video with matching appearances"
                                : "Full original photograph")}
                          </p>
                        </div>
                        <a
                          href={privateUrl(item.download_url)}
                          download
                          aria-label={`Download ${item.title}`}
                        >
                          <Download size={17} />
                        </a>
                      </div>
                      {item.kind === "video" && (
                        <div className="timestamp-list">
                          <span>You appear at</span>
                          {item.timestamps.map((value) => (
                            <button
                              key={value}
                              onClick={() => openMedia(item, value)}
                              aria-label={`Jump to ${timestamp(value)} in ${item.title}`}
                            >
                              {timestamp(value)}
                            </button>
                          ))}
                        </div>
                      )}
                    </article>
                  ))}
                </div>
                {!shown.length && (
                  <p className="empty-state">
                    No {filter === "video" ? "videos" : "photographs"} in this
                    search.
                  </p>
                )}
              </>
            )}
          </section>
        )}

        <section className="how-section" id="how-it-works">
          <div className="how-heading">
            <p className="eyebrow">LESS SCROLLING. MORE REMINISCING.</p>
            <h2>Back to the good bits.</h2>
            <p>Your trip album, in three simple steps.</p>
          </div>
          <div className="how-grid">
            <div>
              <span>01</span>
              <Camera size={24} strokeWidth={1.3} />
              <h3>Show up as yourself.</h3>
              <p>
                {direct
                  ? "One clear, well-lit selfie with only your face is all it takes."
                  : "A selfie is all it takes. Add a few angles to help us find you in the crowd."}
              </p>
            </div>
            <div>
              <span>02</span>
              <Sparkles size={24} strokeWidth={1.3} />
              <h3>Find your moments.</h3>
              <p>
                From group shots to video cameos, find the original memories
                you&apos;re part of.
              </p>
            </div>
            <div>
              <span>03</span>
              <Download size={24} strokeWidth={1.3} />
              <h3>Take the trip home.</h3>
              <p>
                Save a favorite, select a few, or download everything together
                as a ZIP.
              </p>
            </div>
          </div>
        </section>
        <section className="closing-note">
          <Leaf size={23} strokeWidth={1.2} />
          <p>
            Some trips end.
            <br />
            <em>The good ones stay with you.</em>
          </p>
          <span>HERE&apos;S TO OURS.</span>
        </section>
      </main>
      <footer>
        <a className="brand" href="#">
          trip memories<span className="brand-dot">.</span>
        </a>
        <p>Made for eight friends. And all the stories in between.</p>
        <button onClick={() => setPrivacyOpen(true)}>
          <LockKeyhole size={12} /> Privacy & your data
        </button>
      </footer>

      <dialog
        ref={privacyDialog}
        className="privacy-dialog"
        onCancel={() => setPrivacyOpen(false)}
        onClose={() => setPrivacyOpen(false)}
        aria-labelledby="privacy-title"
      >
        <button
          className="dialog-close"
          aria-label="Close privacy details"
          onClick={() => setPrivacyOpen(false)}
        >
          <X size={20} />
        </button>
        <ShieldCheck size={28} />
        <h2 id="privacy-title">Your face, your choice.</h2>
        <p>
          {demo
            ? "This milestone performs no face recognition. Reference photos are discarded after validation."
            : "Your selfie is used to recognize you among consenting trip participants and find your original photos and videos. It is encrypted in private temporary storage, removed after processing, and expires within 30 minutes if processing cannot finish. Search embeddings are not retained."}
        </p>
        <p>
          Your access session expires after one hour by default. Delete this
          session below to remove search records and invalidate its temporary
          exports. Downloads already saved to your device cannot be recalled.
        </p>
        <p>
          {direct
            ? "The album contains unnamed face features, indexed with the trip participants’ consent. No enrollment or review is needed for a search. Withdrawing album processing consent purges the complete face index."
            : "Enrollment references and indexed face vectors are retained only with explicit consent."}
        </p>
        <p>
          {publicSource
            ? "The trip owner has shared the original Google Drive folder with anyone who has its link. These originals are publicly accessible through Google Drive. Your selfie, search results and exports remain tied to this browser session."
            : "Original trip media remains in the private Google Drive folder."}
        </p>
        <p>{privacyContact}</p>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        {unlocked && (
          <button
            className="primary-button full"
            disabled={busy}
            onClick={forget}
          >
            {busy ? "Deleting…" : "Delete my session & search data"}
          </button>
        )}
        <p className="card-footnote">
          Deleting data does not delete downloads already saved to your device.
        </p>
      </dialog>
      <dialog
        ref={viewerDialog}
        className="viewer-dialog"
        onCancel={() => setViewing(null)}
        onClose={() => setViewing(null)}
        aria-labelledby="viewer-title"
      >
        <button
          className="dialog-close"
          aria-label="Close photo"
          onClick={() => setViewing(null)}
        >
          <X size={22} />
        </button>
        {viewing && (
          <>
            {viewing.kind === "video" ? (
              <video
                key={viewing.id}
                ref={videoRef}
                controls
                playsInline
                crossOrigin="use-credentials"
                preload="metadata"
                poster={privateUrl(viewing.preview_url)}
                src={privateUrl(
                  viewing.playback_url ??
                    viewing.original_url ??
                    viewing.preview_url,
                )}
                onLoadedMetadata={() => {
                  if (videoRef.current)
                    videoRef.current.currentTime = videoAt / 1000;
                }}
                onError={() =>
                  setNotice(
                    "This video could not be played. Download the original or ask the administrator to check its browser-compatible preview.",
                  )
                }
              />
            ) : (
              <img
                src={privateUrl(
                  viewingPreview
                    ? viewing.preview_url
                    : (viewing.original_url ?? viewing.preview_url),
                )}
                alt={viewing.title}
              />
            )}
            <div>
              <h2 id="viewer-title">{viewing.title}</h2>
              <p>
                {viewing.filename}
                {demo
                  ? " · Synthetic original illustration"
                  : viewingPreview
                    ? " · Whole-image preview; download the original for full quality"
                    : " · Complete original media"}
              </p>
              {viewing.kind === "video" && (
                <div className="timestamp-list">
                  {viewing.timestamps.map((value) => (
                    <button
                      key={value}
                      onClick={() => setVideoAt(value)}
                      aria-label={`Seek to ${timestamp(value)}`}
                    >
                      {timestamp(value)}
                    </button>
                  ))}
                  <button
                    disabled={busy || exporting}
                    onClick={() => download([viewing.id], videoAt)}
                  >
                    Generate clip around {timestamp(videoAt)}
                  </button>
                </div>
              )}
              <a
                className="outline-button"
                href={privateUrl(viewing.download_url)}
                download
              >
                <Download size={16} /> Download original
              </a>
            </div>
          </>
        )}
      </dialog>
    </>
  );
}
