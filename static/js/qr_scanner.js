// qr_scanner.js - QR scanning for the existing Entry / Exit desk (templates/ngo/attendance_sheet.html)
//
// What it does (step by step):
//   1. The NGO admin clicks "Scan QR". The camera (webcam or phone camera) starts.
//   2. Every moment a video picture is checked for a QR code.
//   3. The QR code only contains the Volunteer ID (e.g. VOL-7K3PQ2).
//   4. That ID is sent to the SAME desk URL, with the SAME "Entry / Exit" choice, as if the admin had
//      typed it. The server runs the existing check-in / check-out code (ID exists? approved? already
//      checked in? ...) and answers with the message and the volunteer's details.
//   5. The result card shows them, the list and numbers on the page are refreshed, and the camera
//      keeps running for the next volunteer.
//
// How the QR picture is read:
//   * Browsers that have the built-in BarcodeDetector (Chrome / Edge on Android, Mac ...) use it.
//   * Every other browser uses the small "jsQR" library. Put a copy at static/js/jsQR.js for offline use;
//     if that file is missing the library is loaded from the internet (CDN).

(function () {
    var scanner = document.getElementById("qrScanner");
    var toggleButton = document.getElementById("scanToggle");
    if (!scanner || !toggleButton) {
        return;                                   // the desk is not open today: nothing to do
    }

    var video = document.getElementById("qrVideo");
    var statusText = document.getElementById("qrStatus");
    var stopButton = document.getElementById("scanStop");
    var photoInput = document.getElementById("qrPhoto");
    var resultBox = document.getElementById("scanResult");
    var deskForm = document.querySelector(".desk-form");

    var stream = null;
    var running = false;
    var busy = false;                              // true while the server is answering a scan
    var lastCode = "";
    var lastCodeTime = 0;
    var canvas = document.createElement("canvas");
    var context = canvas.getContext("2d", { willReadFrequently: true });
    var nativeDetector = null;
    var jsQrLoading = null;

    // A Volunteer QR code is exactly the Volunteer ID: VOL- and 6 letters/digits.
    var CODE_PATTERN = /^VOL-[A-Z0-9]{6}$/i;

    // ---------- the decoders ----------

    if ("BarcodeDetector" in window) {
        try {
            nativeDetector = new BarcodeDetector({ formats: ["qr_code"] });
        } catch (error) {
            nativeDetector = null;
        }
    }

    function loadScript(url) {
        return new Promise(function (resolve, reject) {
            var tag = document.createElement("script");
            tag.src = url;
            tag.onload = resolve;
            tag.onerror = function () { reject(new Error("could not load " + url)); };
            document.head.appendChild(tag);
        });
    }

    // Loads jsQR once: first our own copy, then two public CDNs.
    function ensureJsQr() {
        if (window.jsQR) {
            return Promise.resolve();
        }
        if (!jsQrLoading) {
            var sources = [
                "/static/js/jsQR.js",
                "https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js",
                "https://cdnjs.cloudflare.com/ajax/libs/jsQR/1.4.0/jsQR.min.js"
            ];
            jsQrLoading = sources.reduce(function (chain, url) {
                return chain.catch(function () {
                    return loadScript(url).then(function () {
                        if (!window.jsQR) { throw new Error("jsQR missing"); }
                    });
                });
            }, Promise.reject(new Error("start")));
        }
        return jsQrLoading;
    }

    // Reads a QR code from a video frame or an image. Returns the text, or "" when there is none.
    function readQr(source, width, height) {
        if (nativeDetector) {
            return nativeDetector.detect(source).then(function (found) {
                return found.length ? found[0].rawValue : "";
            }).catch(function () { return ""; });
        }
        return ensureJsQr().then(function () {
            canvas.width = width;
            canvas.height = height;
            context.drawImage(source, 0, 0, width, height);
            var picture = context.getImageData(0, 0, width, height);
            var found = window.jsQR(picture.data, width, height, { inversionAttempts: "dontInvert" });
            return found ? found.data : "";
        });
    }

    // ---------- camera on / off ----------

    function setStatus(text) {
        statusText.textContent = text;
    }

    function startCamera() {
        scanner.hidden = false;
        toggleButton.textContent = "📷 Hide scanner";

        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            setStatus("The camera needs a secure page (https:// or http://localhost). " +
                      "You can still use \"Scan from a photo\" below, or type the ID.");
            return;
        }
        setStatus("Starting camera...");
        navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false })
            .then(function (mediaStream) {
                stream = mediaStream;
                video.srcObject = mediaStream;
                return video.play();
            })
            .then(function () {
                running = true;
                setStatus("Hold the volunteer's QR code inside the frame.");
                if (!nativeDetector) {
                    ensureJsQr().catch(function () {
                        setStatus("The QR reader could not be loaded (no internet?). " +
                                  "Copy jsQR.js into static/js/ or type the ID.");
                    });
                }
                requestAnimationFrame(scanLoop);
            })
            .catch(function (error) {
                var denied = error && (error.name === "NotAllowedError" || error.name === "SecurityError");
                setStatus(denied ? "Camera permission was refused. Allow the camera for this site and try again."
                                 : "No camera could be started on this device.");
            });
    }

    function stopCamera() {
        running = false;
        if (stream) {
            stream.getTracks().forEach(function (track) { track.stop(); });
            stream = null;
        }
        video.srcObject = null;
        scanner.hidden = true;
        toggleButton.textContent = "📷 Scan QR";
    }

    toggleButton.addEventListener("click", function () {
        if (scanner.hidden) { startCamera(); } else { stopCamera(); }
    });
    stopButton.addEventListener("click", stopCamera);
    window.addEventListener("pagehide", stopCamera);

    // ---------- the scanning loop (about 6 pictures per second) ----------

    var lastCheck = 0;

    function scanLoop(time) {
        if (!running) {
            return;
        }
        if (!busy && time - lastCheck > 160 && video.readyState >= 2 && video.videoWidth > 0) {
            lastCheck = time;
            readQr(video, video.videoWidth, video.videoHeight).then(handleText);
        }
        requestAnimationFrame(scanLoop);
    }

    // "Scan from a photo": works even when the page has no camera permission (e.g. plain http on a phone)
    photoInput.addEventListener("change", function () {
        var file = photoInput.files && photoInput.files[0];
        photoInput.value = "";
        if (!file) { return; }
        var picture = new Image();
        picture.onload = function () {
            readQr(picture, picture.naturalWidth, picture.naturalHeight).then(function (text) {
                if (!text) {
                    showResult(false, "No QR code was found in that photo. Try again, closer and in good light.", null);
                } else {
                    handleText(text, true);
                }
                URL.revokeObjectURL(picture.src);
            });
        };
        picture.src = URL.createObjectURL(file);
    });

    // ---------- a QR code was read ----------

    function handleText(text, fromPhoto) {
        text = (text || "").trim();
        if (text === "" || busy) {
            return;
        }
        var now = Date.now();
        if (text === lastCode && now - lastCodeTime < 4000) {
            return;                                // the camera still sees the same code: ignore it
        }
        lastCode = text;
        lastCodeTime = now;

        if (!CODE_PATTERN.test(text)) {
            showResult(false, "This is not a Volunteer QR code.", null);
            return;
        }
        sendToDesk(text.toUpperCase());
    }

    // Sends the Volunteer ID to the existing desk route, exactly like the typed form does.
    function sendToDesk(code) {
        busy = true;
        setStatus("Checking " + code + " ...");

        var mode = document.querySelector("input[name='action']:checked");
        var data = new FormData();
        data.append("action", mode ? mode.value : "check_in");
        data.append("volunteer_code", code);

        // getAttribute, not deskForm.action: the radio buttons are named "action" and would hide the form's own property
        fetch(deskForm.getAttribute("action"), {
            method: "POST",
            body: data,
            headers: { "X-Requested-With": "fetch" },
            credentials: "same-origin"
        })
            .then(function (response) {
                if (!response.ok) { throw new Error("server " + response.status); }
                return response.json();
            })
            .then(function (answer) {
                showResult(answer.ok, answer.message, answer.volunteer);
                if (answer.ok && navigator.vibrate) { navigator.vibrate(120); }
                return refreshDesk();
            })
            .catch(function () {
                showResult(false, "Could not reach the server. Please check the connection and scan again " +
                                  "(or log in again if your session ended).", null);
            })
            .then(function () {
                busy = false;
                if (running) { setStatus("Ready for the next volunteer."); }
            });
    }

    // ---------- show the result and the volunteer's details ----------
    // (everything is added with textContent, so a name can never be treated as HTML)

    function addDetail(list, label, value) {
        var item = document.createElement("li");
        var name = document.createElement("span");
        name.className = "muted";
        name.textContent = label + ": ";
        item.appendChild(name);
        item.appendChild(document.createTextNode(value));
        list.appendChild(item);
    }

    function showResult(ok, message, volunteer) {
        resultBox.hidden = false;
        resultBox.className = "scan-result " + (ok ? "ok" : "bad");
        resultBox.textContent = "";

        var heading = document.createElement("strong");
        heading.className = "scan-message";
        // the server's success messages already start with a tick, so only errors get a cross
        heading.textContent = ok ? message : "✖ " + message;
        resultBox.appendChild(heading);

        if (volunteer) {
            var list = document.createElement("ul");
            list.className = "scan-details";
            addDetail(list, "Name", volunteer.name);
            addDetail(list, "Volunteer ID", volunteer.code);
            addDetail(list, "Email", volunteer.email);
            addDetail(list, "Phone", volunteer.phone);
            addDetail(list, "City", volunteer.city);
            addDetail(list, "Skills", volunteer.skills);
            addDetail(list, "Status", volunteer.state);
            addDetail(list, "Entry", volunteer.check_in);
            addDetail(list, "Exit", volunteer.check_out);
            if (volunteer.hours !== null && volunteer.hours !== undefined) {
                addDetail(list, "Hours", String(volunteer.hours));
            }
            resultBox.appendChild(list);
        }
    }

    // After a scan, reload only the numbers and the volunteer list (the camera keeps running).
    function refreshDesk() {
        return fetch(window.location.href, { credentials: "same-origin" })
            .then(function (response) { return response.text(); })
            .then(function (html) {
                var page = new DOMParser().parseFromString(html, "text/html");
                ["deskStats", "rosterPanel"].forEach(function (id) {
                    var fresh = page.getElementById(id);
                    var old = document.getElementById(id);
                    if (fresh && old) { old.replaceWith(fresh); }
                });
            })
            .catch(function () { /* the list will update on the next page load */ });
    }
})();
