const base = (process.env.NEXT_PUBLIC_API_BASE ?? "").replace(/\/$/, "");

export function privateUrl(path: string): string {
  return path.startsWith("/api/") ? `${base}${path}` : path;
}

export async function api(path: string, options: RequestInit = {}) {
  let response: Response;
  try {
    response = await fetch(privateUrl(`/api/v1${path}`), {
      ...options,
      signal: options.signal ?? AbortSignal.timeout(30_000),
      credentials: "include",
      cache: "no-store",
    });
  } catch {
    throw new Error(
      "The request could not finish. Check your connection and try again.",
    );
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const message =
      response.status === 401 && path !== "/access"
        ? "Your session is locked. Enter the trip code again."
        : typeof data.detail === "string"
          ? data.detail
          : "Something went wrong. Please try again.";
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response;
}

export async function compressedReference(file: File): Promise<File> {
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () =>
        reject(
          new Error(
            "This photo could not be opened. Choose JPEG, PNG, or WebP.",
          ),
        );
      image.src = url;
    });
    const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(image.width * scale);
    canvas.height = Math.round(image.height * scale);
    const context = canvas.getContext("2d");
    if (!context)
      throw new Error("Photo preparation is unavailable in this browser.");
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(
        (value) =>
          value
            ? resolve(value)
            : reject(new Error("The photo could not be prepared.")),
        "image/jpeg",
        0.85,
      ),
    );
    if (blob.size > 1_000_000)
      throw new Error(
        "Choose a smaller reference photo (under 1 MB after preparation).",
      );
    return new File([blob], "reference.jpg", { type: "image/jpeg" });
  } finally {
    URL.revokeObjectURL(url);
  }
}

export function upload(
  files: File[],
  consent: boolean,
  progress: (value: number) => void,
): Promise<{ id: string; mode: string }> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", privateUrl("/api/v1/searches"));
    request.withCredentials = true;
    request.timeout = 120_000;
    request.upload.onprogress = (event) => {
      if (event.lengthComputable)
        progress(Math.round((event.loaded / event.total) * 100));
    };
    request.onerror = () =>
      reject(
        new Error("The upload failed. Check your connection and try again."),
      );
    request.ontimeout = () =>
      reject(new Error("The upload timed out. Try a smaller photo."));
    request.onload = () => {
      let value;
      try {
        value = JSON.parse(request.responseText);
      } catch {
        reject(new Error("The upload service is unavailable."));
        return;
      }
      if (request.status < 200 || request.status >= 300) {
        reject(
          Object.assign(
            new Error(
              typeof value.detail === "string"
                ? value.detail
                : "The upload was rejected.",
            ),
            { status: request.status },
          ),
        );
      } else resolve(value);
    };
    const body = new FormData();
    files.forEach((file) => body.append("references", file));
    body.append("consent", String(consent));
    progress(0);
    request.send(body);
  });
}

export function timestamp(milliseconds: number): string {
  const seconds = Math.floor(milliseconds / 1000);
  return `${Math.floor(seconds / 60)
    .toString()
    .padStart(2, "0")}:${(seconds % 60).toString().padStart(2, "0")}`;
}
