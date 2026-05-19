/**
 * recorder.js — Vanilla MediaRecorder-based audio capture for repRouser.
 *
 * For each .voicemail-block[data-official-id] on the page, wires up:
 *  - Record button: starts getUserMedia + MediaRecorder
 *  - Stop button: stops recording, shows playback + "Use this recording" button
 *  - Use this recording: POSTs blob to /audio/{officialId}, stashes returned URL
 *    in the hidden input audio_url_{officialId}
 */

(function () {
  "use strict";

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    document.querySelectorAll(".voicemail-block").forEach(function (block) {
      var notice = document.createElement("p");
      notice.style.color = "#c00";
      notice.textContent =
        "Audio recording is not supported in this browser. Please use a modern browser to leave a voicemail.";
      block.prepend(notice);
      var controls = block.querySelector(".recorder-controls");
      if (controls) controls.style.display = "none";
    });
    return;
  }

  document.querySelectorAll(".voicemail-block").forEach(function (block) {
    var officialId = block.getAttribute("data-official-id");
    if (!officialId) return;

    var recordBtn = block.querySelector(".record-btn");
    var stopBtn = block.querySelector(".stop-btn");
    var indicator = block.querySelector(".recording-indicator");
    var playbackArea = block.querySelector(".playback-area");
    var playbackAudio = block.querySelector(".playback-audio");
    var useBtn = block.querySelector(".use-recording-btn");
    var uploadStatus = block.querySelector(".upload-status");
    var hiddenInput = document.getElementById("audio_url_" + officialId);

    var mediaRecorder = null;
    var chunks = [];
    var recordedBlob = null;
    var stream = null;

    recordBtn.addEventListener("click", function () {
      chunks = [];
      recordedBlob = null;

      navigator.mediaDevices
        .getUserMedia({ audio: true })
        .then(function (s) {
          stream = s;
          mediaRecorder = new MediaRecorder(s);

          mediaRecorder.addEventListener("dataavailable", function (e) {
            if (e.data && e.data.size > 0) {
              chunks.push(e.data);
            }
          });

          mediaRecorder.addEventListener("stop", function () {
            recordedBlob = new Blob(chunks, { type: "audio/webm" });
            var url = URL.createObjectURL(recordedBlob);
            playbackAudio.src = url;
            playbackArea.style.display = "block";
            uploadStatus.textContent = "";
            // Stop all tracks
            stream.getTracks().forEach(function (t) { t.stop(); });
          });

          mediaRecorder.start();
          recordBtn.style.display = "none";
          stopBtn.style.display = "inline-block";
          indicator.style.display = "inline";
        })
        .catch(function (err) {
          var msg = document.createElement("p");
          msg.style.color = "#c00";
          msg.textContent = "Could not access microphone: " + err.message;
          block.querySelector(".recorder-controls").after(msg);
        });
    });

    stopBtn.addEventListener("click", function () {
      if (mediaRecorder && mediaRecorder.state !== "inactive") {
        mediaRecorder.stop();
      }
      stopBtn.style.display = "none";
      recordBtn.style.display = "inline-block";
      indicator.style.display = "none";
    });

    useBtn.addEventListener("click", function () {
      if (!recordedBlob) return;

      uploadStatus.textContent = "Uploading…";
      useBtn.disabled = true;

      var formData = new FormData();
      formData.append("audio", recordedBlob, "recording.webm");

      fetch("/audio/" + officialId, {
        method: "POST",
        body: formData,
      })
        .then(function (resp) {
          if (!resp.ok) {
            throw new Error("Upload failed (" + resp.status + ")");
          }
          return resp.json();
        })
        .then(function (data) {
          hiddenInput.value = data.url;
          uploadStatus.textContent = "Recording saved.";
          uploadStatus.style.color = "green";
          useBtn.disabled = false;
        })
        .catch(function (err) {
          uploadStatus.textContent = "Upload failed: " + err.message;
          uploadStatus.style.color = "#c00";
          useBtn.disabled = false;
        });
    });
  });
})();
