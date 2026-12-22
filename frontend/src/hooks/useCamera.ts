import { useCallback, useEffect, useRef, useState } from "react";

export type FacingMode = "user" | "environment";

/**
 * Webcam access via getUserMedia.
 *
 * The <video> preview may be mirrored with CSS for a natural selfie view, but
 * `capture()` always draws the raw, un-mirrored frame, so the selfie the backend
 * receives looks like any other photo of the person.
 */
export function useCamera() {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  // Every start()/stop() bumps the generation; a slower, superseded start() discards its stream.
  // Starts are also queued so two getUserMedia calls never race (React StrictMode runs effects twice).
  const generation = useRef(0);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const [active, setActive] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const release = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setActive(false);
  }, []);

  const stop = useCallback(() => {
    generation.current += 1;
    release();
  }, [release]);

  const start = useCallback(
    (facingMode: FacingMode = "user") => {
      const gen = ++generation.current;
      const run = async () => {
        if (gen !== generation.current) return; // superseded before it began
        release();
        setError(null);
        if (!navigator.mediaDevices?.getUserMedia) {
          setError("This browser cannot access a camera. Use a recent Chrome, Edge, Firefox or Safari over HTTPS.");
          return;
        }
        try {
          const stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode, width: { ideal: 1280 }, height: { ideal: 720 } },
            audio: false,
          });
          if (gen !== generation.current) {
            stream.getTracks().forEach((track) => track.stop());
            return;
          }
          streamRef.current = stream;
          if (videoRef.current) {
            videoRef.current.srcObject = stream;
            await videoRef.current.play();
          }
          setActive(true);
        } catch (err) {
          if (gen !== generation.current) return;
          const name = (err as DOMException).name;
          setError(
            name === "NotAllowedError"
              ? "Camera permission was denied. Allow camera access in your browser and try again."
              : name === "NotFoundError"
                ? "No camera was found on this device."
                : `Could not start the camera (${name}).`,
          );
        }
      };
      queue.current = queue.current.then(run, run);
      return queue.current;
    },
    [release],
  );

  const capture = useCallback(async (quality = 0.92): Promise<Blob> => {
    const video = videoRef.current;
    if (!video || !video.videoWidth) throw new Error("Camera is not ready");
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas is not supported");
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("Capture failed"))), "image/jpeg", quality),
    );
  }, []);

  useEffect(() => stop, [stop]);

  return { videoRef, active, error, start, stop, capture };
}
