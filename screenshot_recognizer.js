/*
 * Browser-side relic screenshot recognizer.
 *
 * Port of import_relics_from_screenshot.py to plain JavaScript + OpenCV.js.
 * No server, no Python and no build step are required: load this file with a
 * normal <script> tag (or require() it in Node), then call
 * createScreenshotRecognizer({ relics }).recognize(fileBlob, element, onProgress).
 *
 * OpenCV.js is lazy-loaded from the pinned jsDelivr URL below. The full build
 * exposes findContours, matchTemplate (with masks), connectedComponentsWithStats,
 * morphologyEx, Canny, Sobel, calcHist/compareHist, ORB and BFMatcher.
 *
 * NOTE ON SIFT: OpenCV.js builds normally do not expose SIFT_create(). The
 * Python importer's 12% SIFT score is therefore approximated with ORB
 * descriptors and Hamming-distance ratio tests (SIFT_SCORE_WEIGHT stays 0.12).
 * Everything else (thresholds, NMS, star blobs, coarse shortlist of 24, fine
 * sizes, rescue pass, unique assignment, minimum score 34.0) is ported as-is.
 *
 * The public icon URLs (https://www.purrwikimania.com/assets/relics/<id>.webp)
 * send Access-Control-Allow-Origin: *, so images are loaded with
 * crossOrigin='anonymous' and decoded through a canvas. Icons are cached in
 * memory per URL; OpenCV Mats are cached per cv instance.
 */
(function (root) {
  'use strict';

  var OPENCV_JS_URL = 'https://cdn.jsdelivr.net/npm/@techstark/opencv-js@4.9.0-release.3/dist/opencv.js';
  var ICON_URL_TEMPLATE = 'https://www.purrwikimania.com/assets/relics/{id}.webp';

  var QUALITIES = ['Gold', 'Orange', 'Purple', 'Blue'];
  var SLOT_NORM = 120;
  var REFERENCE_WIDTH = 986;
  var REFERENCE_HEIGHT = 1760;
  var FALLBACK_CARD_SIZE = 165;
  var FALLBACK_SLOTS = [
    [150, 455], [387, 455], [625, 455], [852, 455],
    [176, 875], [389, 875],
    [176, 1145], [389, 1145], [620, 1145], [846, 1145]
  ];

  var DEFAULT_MINIMUM_SCORE = 34.0;
  var CANDIDATE_MAX_POOL = null; // None = match every series, same as Python.
  var NMS_IOU_THRESHOLD = 0.40;
  var ROW_GROUP_RATIO = 0.55;
  var BOTTOM_ROW_HEIGHT_RATIO = 0.95;
  var OVERSIZED_CARD_RATIO = 1.15;
  var MIN_CARD_WIDTH_RATIO = 0.85;
  var MIN_CONTOUR_FILL = 0.40;

  var COARSE_ICON_SIZES = [56, 72, 88];
  var SHORTLIST_LIMIT = 24;
  var FINE_ICON_SIZES = [44, 56, 68, 76, 86, 96, 106];
  var MATCH_BGR_WEIGHT = 0.46;
  var MATCH_EDGE_WEIGHT = 0.32;
  var MATCH_COLOR_WEIGHT = 0.22;
  var MATCH_SCORE_WEIGHT = 0.88;
  var SIFT_SCORE_WEIGHT = 0.12; // Kept name/weight for Python parity; ORB provides the features.
  var SIFT_RATIO = 0.75;
  var SIFT_FEATURE_CAP = 16;
  var RESCUE_BELOW_SCORE = 40.0;
  var RESCUE_CHECK_BELOW_SCORE = 55.0;
  var RESCUE_MARGIN = 10.0;
  var RESCUE_CROP_SCALE = 1.3;
  var RESCUE_SCREEN_SCALES = [0.9625, 1.0, 1.0375, 1.075, 1.1125, 1.15, 1.1875];

  var iconImagePromises = new Map();
  var iconMatCaches = new WeakMap();
  var cvReadyPromise = null;

  /* ------------------------------------------------------------------ */
  /* Generic helpers                                                     */
  /* ------------------------------------------------------------------ */

  // Python's round() is half-to-even; Math.round() is not. Keeping the same
  // rounding rule matters for a handful of box/crop dimensions.
  function pyRound(value) {
    if (!isFinite(value)) return 0;
    var floor = Math.floor(value);
    var rest = value - floor;
    if (rest > 0.5) return floor + 1;
    if (rest < 0.5) return floor;
    return floor % 2 === 0 ? floor : floor + 1;
  }

  function round1(value) {
    return pyRound(value * 10) / 10;
  }

  function median(values) {
    if (!values || !values.length) return 0;
    var sorted = values.slice().sort(function (a, b) { return a - b; });
    var mid = sorted.length >> 1;
    return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function percentile(values, p) {
    if (!values || !values.length) return 0;
    var sorted = values.slice().sort(function (a, b) { return a - b; });
    var index = (sorted.length - 1) * (p / 100);
    var lo = Math.floor(index);
    var hi = Math.ceil(index);
    if (lo === hi) return sorted[lo];
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (index - lo);
  }

  // Mat.roi() exposes a compact `data` view whose bytes are not row-aligned;
  // reading it as data[y * cols + x] silently returns pixels from wrong rows.
  // ucharPtr() gives the real base address of a row in the parent buffer.
  function pixelRow(mat, y) {
    var channels = mat.elemSize ? mat.elemSize() : 1;
    return new Uint8Array(mat.data.buffer, mat.ucharPtr(y, 0).byteOffset, mat.cols * channels);
  }

  function countNonZeroBytes(data, threshold) {
    var count = 0;
    for (var i = 0; i < data.length; i++) {
      if (threshold === undefined ? data[i] !== 0 : data[i] > threshold) count++;
    }
    return count;
  }

  function oddKernel(cv, value, minimum) {
    var size = Math.max(minimum, pyRound(value));
    if (size % 2 === 0) size += 1;
    return new cv.Mat(size, size, cv.CV_8UC1, new cv.Scalar(1, 1, 1, 1));
  }

  function yieldToUI() {
    return new Promise(function (resolve) {
      if (typeof setTimeout === 'function') setTimeout(resolve, 0);
      else resolve();
    });
  }

  function emitProgress(onProgress, phase, current, total, message) {
    if (typeof onProgress !== 'function') return;
    try {
      onProgress({ phase: phase, current: current, total: total, message: message || phase });
    } catch (ignored) {
      // Progress callbacks must never break recognition.
    }
  }

  function mapLimit(items, limit, mapper) {
    var index = 0;
    var results = new Array(items.length);
    var workers = [];
    var workerCount = Math.min(limit, items.length);
    for (var w = 0; w < workerCount; w++) {
      workers.push((async function () {
        while (index < items.length) {
          var current = index++;
          results[current] = await mapper(items[current], current);
        }
      })());
    }
    return Promise.all(workers).then(function () { return results; });
  }

  /* ------------------------------------------------------------------ */
  /* OpenCV.js loading and image decoding                                */
  /* ------------------------------------------------------------------ */

  function awaitCv(cv) {
    return new Promise(function (resolve, reject) {
      if (!cv) return reject(new Error('OpenCV.js failed to load.'));
      var settled = false;
      var finish = function () {
        if (settled) return;
        settled = true;
        // Never resolve with cv itself: OpenCV.js is a custom thenable, so a
        // Promise would keep adopting it forever. Wrap it in a plain object.
        resolve({ cv: cv });
      };
      try {
        if (typeof cv.then === 'function') {
          cv.then(finish); // opencv.js uses a custom thenable, not a Promise.
        } else if (cv.Mat && typeof cv.cvtColor === 'function') {
          finish();
        }
      } catch (error) {
        reject(error);
        return;
      }
      if (!settled && typeof setTimeout === 'function') {
        var started = Date.now();
        var poll = function () {
          if (settled) return;
          if (cv.Mat && typeof cv.cvtColor === 'function') return finish();
          if (Date.now() - started > 30000) {
            settled = true;
            return reject(new Error('Timed out waiting for OpenCV.js to initialise.'));
          }
          setTimeout(poll, 50);
        };
        setTimeout(poll, 50);
      }
    });
  }

  function loadOpenCV() {
    if (root.cv) {
      if (!cvReadyPromise) cvReadyPromise = awaitCv(root.cv);
      return cvReadyPromise;
    }
    if (typeof document === 'undefined' || !document.createElement) {
      return Promise.reject(new Error('OpenCV.js is not available and no document exists to load it.'));
    }
    return new Promise(function (resolve, reject) {
      var script = document.createElement('script');
      script.src = OPENCV_JS_URL;
      script.async = true;
      script.onload = function () {
        if (!root.cv) return reject(new Error('OpenCV.js script loaded but window.cv is missing.'));
        cvReadyPromise = awaitCv(root.cv);
        cvReadyPromise.then(resolve, reject);
      };
      script.onerror = function () { reject(new Error('Could not load OpenCV.js from ' + OPENCV_JS_URL)); };
      (document.head || document.documentElement).appendChild(script);
    });
  }

  function drawableToImageData(drawable, width, height) {
    var canvas;
    if (typeof OffscreenCanvas === 'function') canvas = new OffscreenCanvas(width, height);
    else if (typeof document !== 'undefined' && document.createElement) {
      canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
    } else {
      throw new Error('No canvas implementation available for image decoding.');
    }
    var context = canvas.getContext('2d', { willReadFrequently: true });
    if (!context) throw new Error('Unable to obtain a 2D canvas context.');
    context.drawImage(drawable, 0, 0, width, height);
    return context.getImageData(0, 0, width, height);
  }

  function imageElementToImageData(img) {
    if (img.imageData && img.imageData.data && img.imageData.width && img.imageData.height) {
      return img.imageData; // Test harness / pre-decoded image.
    }
    var width = img.naturalWidth || img.width;
    var height = img.naturalHeight || img.height;
    if (!width || !height) throw new Error('Decoded image has no dimensions.');
    return drawableToImageData(img, width, height);
  }

  function blobToImageData(blob) {
    // Convenience for tests: an {width, height, data} object is ImageData-like.
    if (blob && blob.width && blob.height && blob.data) return Promise.resolve(blob);
    if (typeof createImageBitmap === 'function') {
      return createImageBitmap(blob).then(function (bitmap) {
        var result = drawableToImageData(bitmap, bitmap.width, bitmap.height);
        if (typeof bitmap.close === 'function') bitmap.close();
        return result;
      });
    }
    if (typeof Image === 'function' && typeof URL !== 'undefined' && URL.createObjectURL) {
      return new Promise(function (resolve, reject) {
        var url = URL.createObjectURL(blob);
        var img = new Image();
        img.onload = function () {
          try {
            var result = imageElementToImageData(img);
            URL.revokeObjectURL(url);
            resolve(result);
          } catch (error) {
            URL.revokeObjectURL(url);
            reject(error);
          }
        };
        img.onerror = function () {
          URL.revokeObjectURL(url);
          reject(new Error('Unable to decode the screenshot.'));
        };
        img.src = url;
      });
    }
    return Promise.reject(new Error('No supported image decoder for the screenshot.'));
  }

  function iconUrl(relic) {
    if (relic && relic.image_url) return relic.image_url;
    return ICON_URL_TEMPLATE.replace('{id}', String(relic && relic.id));
  }

  function loadIconImageData(url) {
    var cached = iconImagePromises.get(url);
    if (cached) return cached;
    var promise = new Promise(function (resolve, reject) {
      if (typeof Image === 'undefined') {
        reject(new Error('No Image implementation available for icon ' + url));
        return;
      }
      var img = new Image();
      img.crossOrigin = 'anonymous'; // Purrwikimania CDN returns ACAO: *.
      img.decoding = 'async';
      img.onload = function () {
        try { resolve(imageElementToImageData(img)); }
        catch (error) { reject(error); }
      };
      img.onerror = function () { reject(new Error('Failed to load icon: ' + url)); };
      img.src = url;
    });
    iconImagePromises.set(url, promise);
    promise.catch(function () { iconImagePromises.delete(url); });
    return promise;
  }

  function iconMatCacheFor(cv) {
    var cache = iconMatCaches.get(cv);
    if (!cache) {
      cache = new Map();
      iconMatCaches.set(cv, cache);
    }
    return cache;
  }

  async function getIconMat(cv, relic) {
    var url = iconUrl(relic);
    var cache = iconMatCacheFor(cv);
    if (cache.has(url)) return cache.get(url);
    var imageData = await loadIconImageData(url);
    var rgba = cv.matFromImageData({
      width: imageData.width,
      height: imageData.height,
      data: imageData.data
    });
    var bgra = new cv.Mat();
    cv.cvtColor(rgba, bgra, cv.COLOR_RGBA2BGRA);
    rgba.delete();
    cache.set(url, bgra);
    return bgra;
  }

  /* ------------------------------------------------------------------ */
  /* Quality and star detection                                         */
  /* ------------------------------------------------------------------ */

  function classifyQuality(cv, cardBgr) {
    var h = cardBgr.rows;
    var w = cardBgr.cols;
    if (h < 16 || w < 16) return { quality: null, confidence: 0 };

    var y1 = pyRound(h * 0.18);
    var y2 = pyRound(h * 0.78);
    var x1 = pyRound(w * 0.16);
    var x2 = pyRound(w * 0.84);
    var hsv = new cv.Mat();
    cv.cvtColor(cardBgr, hsv, cv.COLOR_BGR2HSV);
    var hue = [], sat = [], val = [], blue = [], green = [], red = [];
    for (var y = y1; y < y2; y++) {
      var row = pixelRow(cardBgr, y);
      for (var x = x1; x < x2; x++) {
        var p = (y * w + x) * 3;
        var b = row[x * 3];
        var g = row[x * 3 + 1];
        var r = row[x * 3 + 2];
        var hh = hsv.data[p];
        var ss = hsv.data[p + 1];
        var vv = hsv.data[p + 2];
        hue.push(hh); sat.push(ss); val.push(vv);
        blue.push(b); green.push(g); red.push(r);
      }
    }
    hsv.delete();

    var colorfulHigh = [];
    for (var i = 0; i < hue.length; i++) {
      if (sat[i] >= 80 && val[i] >= 65) colorfulHigh.push(i);
    }
    var colorful;
    if (colorfulHigh.length >= Math.max(100, Math.floor(0.04 * hue.length))) {
      colorful = colorfulHigh;
    } else {
      colorful = [];
      for (var j = 0; j < hue.length; j++) {
        if (sat[j] >= 42 && val[j] >= 65) colorful.push(j);
      }
    }
    var totalPixels = hue.length;
    var colorfulCount = colorful.length;
    if (!totalPixels || colorfulCount / totalPixels < 0.04) {
      return { quality: null, confidence: 0 };
    }

    var blueVotes = 0, purpleVotes = 0;
    var goldVotes = 0, orangeVotes = 0;
    for (var k = 0; k < colorfulCount; k++) {
      var idx = colorful[k];
      var h = hue[idx];
      if (h >= 90 && h <= 124) blueVotes++;
      if (h >= 125 && h <= 165) purpleVotes++;
      var warm = h <= 40 || h >= 166;
      if (!warm) continue;
      var denom = Math.max(1.0, red[idx] - blue[idx]);
      var gbRatio = (green[idx] - blue[idx]) / denom;
      var isGold = h >= 19 && h <= 40 && gbRatio >= 0.62 && (green[idx] - blue[idx]) > 20;
      if (isGold) {
        goldVotes++;
      } else if (h <= 18 || h >= 166 || (h <= 22 && gbRatio < 0.62)) {
        orangeVotes++;
      }
    }
    var votes = { Gold: goldVotes, Orange: orangeVotes, Purple: purpleVotes, Blue: blueVotes };
    var bestQuality = QUALITIES[0];
    for (var q = 1; q < QUALITIES.length; q++) {
      if (votes[QUALITIES[q]] > votes[bestQuality]) bestQuality = QUALITIES[q];
    }
    var confidence = votes[bestQuality] / Math.max(1, colorfulCount);
    if (confidence < 0.42) return { quality: null, confidence: 0 };
    return { quality: bestQuality, confidence: confidence };
  }

  function countStarBlobs(cv, colorMask, darkMask, nearDark, cardW, cardH, stripH) {
    var stripW = stripH ? colorMask.length / stripH : 0;
    var fg = new cv.Mat(stripH, stripW, cv.CV_8UC1, new cv.Scalar(0, 0, 0, 0));
    var any = 0;
    for (var i = 0; i < colorMask.length; i++) {
      if (colorMask[i] && nearDark[i]) { fg.data[i] = 255; any++; }
    }
    if (!any) { fg.delete(); return []; }

    var kernel = oddKernel(cv, cardW * 0.04, 3);
    var filled = new cv.Mat();
    cv.morphologyEx(fg, filled, cv.MORPH_CLOSE, kernel);
    kernel.delete();
    fg.delete();
    for (var d = 0; d < darkMask.length; d++) {
      if (darkMask[d]) filled.data[d] = 0;
    }

    var labels = new cv.Mat();
    var stats = new cv.Mat();
    var centroids = new cv.Mat();
    var numLabels = cv.connectedComponentsWithStats(filled, labels, stats, centroids, 8, cv.CV_32S);
    var minArea = Math.max(4, pyRound(cardW * cardH * 0.0005));
    var minDim = Math.max(3, pyRound(Math.min(cardW, cardH) * 0.03));
    var maxH = Math.max(8, pyRound(cardH * 0.25));
    var singleStarW = Math.max(8.0, cardW * 0.145);
    var blobs = [];
    if (stats.rows > 1 && stats.cols >= 5) {
      var sd = stats.data32S;
      var cd = centroids.data64F;
      for (var label = 1; label < numLabels; label++) {
        var base = label * 5;
        var area = sd[base + 4];
        var bw = sd[base + 2];
        var bh = sd[base + 3];
        var cy = cd[label * 2 + 1];
        if (area < minArea || bw < minDim || bh < minDim || bh > maxH || cy < stripH * 0.05) continue;
        if (bw > cardW * 0.23) {
          var count = Math.max(1, Math.min(6, pyRound(bw / singleStarW)));
          var left = sd[base];
          for (var idx = 0; idx < count; idx++) {
            blobs.push([left + (idx + 0.5) * (bw / count), pyRound(area / count)]);
          }
        } else {
          blobs.push([cd[label * 2], area]);
        }
      }
    }
    labels.delete(); stats.delete(); centroids.delete(); filled.delete();

    blobs.sort(function (a, b) { return a[0] - b[0]; });
    var merged = [];
    var minDx = cardW * 0.09;
    for (var b = 0; b < blobs.length; b++) {
      var cx = blobs[b][0];
      var area2 = blobs[b][1];
      if (merged.length && Math.abs(cx - merged[merged.length - 1][0]) < minDx) {
        var prev = merged[merged.length - 1];
        var totalArea = prev[1] + area2;
        merged[merged.length - 1] = [(prev[0] * prev[1] + cx * area2) / totalArea, totalArea];
      } else {
        merged.push([cx, area2]);
      }
    }
    return merged;
  }

  function starBlobs(cv, cardBgr, cardHeight) {
    var h = cardBgr.rows;
    var w = cardBgr.cols;
    var ch = cardHeight === undefined || cardHeight === null ? h : cardHeight;
    var y1 = Math.min(h, pyRound(ch * 0.84));
    var y2 = Math.min(h, pyRound(ch * 1.05));
    var x1 = pyRound(w * 0.08);
    var x2 = pyRound(w * 0.92);
    if (y2 <= y1 || x2 <= x1) return null;
    var strip = cardBgr.roi({ x: x1, y: y1, width: x2 - x1, height: y2 - y1 });
    var stripH = strip.rows;
    var stripW = strip.cols;
    if (!stripH || !stripW || stripH < 6 || stripW < 12) { strip.delete(); return null; }

    var hsv = new cv.Mat();
    cv.cvtColor(strip, hsv, cv.COLOR_BGR2HSV);
    var vals = [];
    for (var i = 0; i < stripH * stripW; i++) vals.push(hsv.data[i * 3 + 2]);
    var bgVal = percentile(vals, 75);
    var darkMask = new Uint8Array(stripH * stripW);
    var darkCount = 0;
    for (var j = 0; j < vals.length; j++) {
      if (vals[j] < 180 && bgVal - vals[j] >= 30) { darkMask[j] = 1; darkCount++; }
    }
    if (darkCount < 6) { hsv.delete(); strip.delete(); return null; }

    var darkMat = new cv.Mat(stripH, stripW, cv.CV_8UC1);
    darkMat.data.set(darkMask);
    var kernel = oddKernel(cv, w * 0.03, 3);
    var dilated = new cv.Mat();
    cv.dilate(darkMat, dilated, kernel);
    var nearDark = new Uint8Array(stripH * stripW);
    for (var n = 0; n < nearDark.length; n++) nearDark[n] = dilated.data[n] ? 1 : 0;
    kernel.delete(); darkMat.delete(); dilated.delete();

    var cyanMask = new Uint8Array(stripH * stripW);
    var yellowMask = new Uint8Array(stripH * stripW);
    var purpleMask = new Uint8Array(stripH * stripW);
    for (var p = 0; p < stripH * stripW; p++) {
      var hh = hsv.data[p * 3];
      var ss = hsv.data[p * 3 + 1];
      var vv = hsv.data[p * 3 + 2];
      if (hh >= 14 && hh <= 38 && ss >= 60 && vv >= 170) yellowMask[p] = 1;
      if (hh >= 84 && hh <= 116 && ss >= 75 && vv >= 155) cyanMask[p] = 1;
      if (hh >= 125 && hh <= 165 && ss >= 75 && vv >= 155) purpleMask[p] = 1;
    }
    hsv.delete(); strip.delete();

    var cyanBlobs = countStarBlobs(cv, cyanMask, darkMask, nearDark, w, ch, stripH);
    var yellowBlobs = countStarBlobs(cv, yellowMask, darkMask, nearDark, w, ch, stripH);
    var purpleBlobs = countStarBlobs(cv, purpleMask, darkMask, nearDark, w, ch, stripH);
    var purpleArea = 0, yellowArea = 0;
    for (var a = 0; a < purpleBlobs.length; a++) purpleArea += purpleBlobs[a][1];
    for (var b = 0; b < yellowBlobs.length; b++) yellowArea += yellowBlobs[b][1];
    if (purpleArea < yellowArea) purpleBlobs = [];
    return { cyan: cyanBlobs, yellow: yellowBlobs, purple: purpleBlobs, width: stripW };
  }

  function estimateStars(cv, cardBgr, cardHeight) {
    var blobs = starBlobs(cv, cardBgr, cardHeight);
    if (!blobs) return 0;
    var cyan = blobs.cyan;
    var yellow = blobs.yellow;
    var purple = blobs.purple;
    if (cyan.length === 1 && !yellow.length && !purple.length) {
      var ratio = cyan[0][0] / blobs.width;
      if (ratio >= 0.35 && ratio <= 0.65) return 6;
    }
    if (yellow.length >= 6 || purple.length >= 6) return 6;
    if (purple.length) return Math.min(5, purple.length);
    if (yellow.length) return Math.min(5, yellow.length);
    if (cyan.length) return 6;
    return 0;
  }

  /* ------------------------------------------------------------------ */
  /* Card and slot detection                                            */
  /* ------------------------------------------------------------------ */

  function splitAxis(projection, start, length, count) {
    if (count <= 1) return [[start, length]];
    var cuts = [0];
    var step = length / count;
    for (var index = 1; index < count; index++) {
      var center = pyRound(index * step);
      var lo = Math.max(cuts[cuts.length - 1] + 10, pyRound(center - step * 0.2));
      var hi = Math.min(length - 10, pyRound(center + step * 0.2));
      var cut = center;
      if (hi > lo) {
        var bestValue = projection[lo];
        cut = lo;
        for (var i = lo + 1; i < hi; i++) {
          if (projection[i] < bestValue) { bestValue = projection[i]; cut = i; }
        }
      }
      cuts.push(cut);
    }
    cuts.push(length);
    var result = [];
    for (var c = 0; c < count; c++) result.push([start + cuts[c], cuts[c + 1] - cuts[c]]);
    return result;
  }

  function iou(a, b) {
    var ix1 = Math.max(a[0], b[0]);
    var iy1 = Math.max(a[1], b[1]);
    var ix2 = Math.min(a[0] + a[2], b[0] + b[2]);
    var iy2 = Math.min(a[1] + a[3], b[1] + b[3]);
    if (ix2 <= ix1 || iy2 <= iy1) return 0;
    var inter = (ix2 - ix1) * (iy2 - iy1);
    var union = a[2] * a[3] + b[2] * b[3] - inter;
    return inter / Math.max(1, union);
  }

  function boxCenterX(box) { return box[0] + box[2] / 2; }
  function boxCenterY(box) { return box[1] + box[3] / 2; }

  function groupIntoRows(items, medianHeight) {
    var ordered = items.slice().sort(function (a, b) { return boxCenterY(a.box) - boxCenterY(b.box); });
    var rows = [];
    for (var i = 0; i < ordered.length; i++) {
      var item = ordered[i];
      var cy = boxCenterY(item.box);
      var prevY = rows.length ? boxCenterY(rows[rows.length - 1][0].box) : null;
      if (prevY === null || Math.abs(cy - prevY) > medianHeight * ROW_GROUP_RATIO) rows.push([item]);
      else rows[rows.length - 1].push(item);
    }
    for (var r = 0; r < rows.length; r++) {
      rows[r].sort(function (a, b) { return a.box[0] - b.box[0]; });
    }
    return rows;
  }

  function detectCards(cv, screenshot) {
    var hImg = screenshot.rows;
    var wImg = screenshot.cols;
    var hsv = new cv.Mat();
    cv.cvtColor(screenshot, hsv, cv.COLOR_BGR2HSV);

    // OpenCV.js Mats are NOT zero-initialised; the Python boolean mask is.
    // Zero it explicitly or untouched bytes leak stale heap data and make
    // contour detection nondeterministic between calls.
    var mask = new cv.Mat(hImg, wImg, cv.CV_8UC1, new cv.Scalar(0, 0, 0, 0));
    for (var p = 0; p < hImg * wImg; p++) {
      var hh = hsv.data[p * 3];
      var ss = hsv.data[p * 3 + 1];
      var vv = hsv.data[p * 3 + 2];
      if (ss >= 42 && vv >= 65 && (hh <= 40 || (hh >= 90 && hh <= 165) || hh >= 166)) mask.data[p] = 255;
    }
    hsv.delete();

    var kernel = oddKernel(cv, wImg * 0.016, 5);
    var closed = new cv.Mat();
    cv.morphologyEx(mask, closed, cv.MORPH_CLOSE, kernel);
    kernel.delete();
    kernel = oddKernel(cv, wImg * 0.007, 3);
    var opened = new cv.Mat();
    cv.morphologyEx(closed, opened, cv.MORPH_OPEN, kernel);
    kernel.delete();
    mask.delete(); closed.delete();

    var contours = new cv.MatVector();
    var hierarchy = new cv.Mat();
    cv.findContours(opened, contours, hierarchy, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE);

    var minW = wImg * 0.13, maxW = wImg * 0.30;
    var minH = wImg * 0.13, maxH = wImg * 0.40;
    var idealW = wImg * 0.215, idealH = wImg * 0.235;
    var splitH = Math.min(maxH, idealH * 1.5);
    var rawBoxes = [];

    for (var ci = 0; ci < contours.size(); ci++) {
      var contour = contours.get(ci);
      var rect = cv.boundingRect(contour);
      var x = rect.x, y = rect.y, bw = rect.width, bh = rect.height;
      if (bw < minW || bh < minH) continue;
      if (cv.contourArea(contour) / (bw * bh) < MIN_CONTOUR_FILL) continue;
      var nCols = bw > maxW ? Math.max(1, Math.min(4, pyRound(bw / idealW))) : 1;
      var nRows = bh > splitH ? Math.max(1, pyRound(bh / idealH)) : 1;

      var subMask = opened.roi({ x: x, y: y, width: bw, height: bh });
      var colProj = new Int32Array(bw);
      for (var cy = 0; cy < bh; cy++) {
        var maskRow = pixelRow(subMask, cy);
        for (var cx = 0; cx < bw; cx++) if (maskRow[cx]) colProj[cx]++;
      }
      subMask.delete();
      var cols = splitAxis(colProj, x, bw, nCols);
      for (var c = 0; c < cols.length; c++) {
        var sx = cols[c][0], sw = cols[c][1];
        if (sw <= 0) continue;
        var colRoi = opened.roi({ x: sx, y: y, width: sw, height: bh });
        var rowProj = new Int32Array(bh);
        for (var ry = 0; ry < bh; ry++) {
          var projRow = pixelRow(colRoi, ry);
          for (var rx = 0; rx < sw; rx++) if (projRow[rx]) rowProj[ry]++;
        }
        colRoi.delete();
        var rows = splitAxis(rowProj, y, bh, nRows);
        for (var rwi = 0; rwi < rows.length; rwi++) {
          var sy = rows[rwi][0], sh = rows[rwi][1];
          if (minW <= sw && sw <= maxW && minH <= sh && sh <= maxH) rawBoxes.push([sx, sy, sw, sh]);
        }
      }
    }
    contours.delete(); hierarchy.delete(); opened.delete();

    var detected = [];
    for (var bi = 0; bi < rawBoxes.length; bi++) {
      var box = rawBoxes[bi];
      var bx = box[0], by = box[1], bWidth = box[2], bHeight = box[3];
      var pad = pyRound(Math.min(bWidth, bHeight) * 0.05);
      var cx1 = Math.max(0, bx - pad), cy1 = Math.max(0, by - pad);
      var cx2 = Math.min(wImg, bx + bWidth + pad), cy2 = Math.min(hImg, by + bHeight + pad);
      var cardCrop = screenshot.roi({ x: cx1, y: cy1, width: cx2 - cx1, height: cy2 - cy1 });
      var boxCrop = screenshot.roi({ x: bx, y: by, width: bWidth, height: bHeight });
      var classified = classifyQuality(cv, boxCrop);
      boxCrop.delete();
      if (!classified.quality) { cardCrop.delete(); continue; }

      var defaultIconCy = by + pyRound(bHeight * 0.43);
      var iconCy = defaultIconCy;
      var iconCx = bx + Math.floor(bWidth / 2);
      var gray = new cv.Mat();
      var edges = new cv.Mat();
      cv.cvtColor(cardCrop, gray, cv.COLOR_BGR2GRAY);
      cv.Canny(gray, edges, 50, 150);
      gray.delete();
      var eW = edges.cols, eH = edges.rows;
      var colEdge = new Int32Array(eW);
      var rowEdge = new Int32Array(eH);
      for (var ey = 0; ey < eH; ey++) {
        for (var ex = 0; ex < eW; ex++) {
          var edgeValue = edges.data[ey * eW + ex];
          colEdge[ex] += edgeValue;
          rowEdge[ey] += edgeValue;
        }
      }
      edges.delete();
      var maxCol = 0, maxRow = 0;
      for (var mci = 0; mci < colEdge.length; mci++) maxCol = Math.max(maxCol, colEdge[mci]);
      for (var mri = 0; mri < rowEdge.length; mri++) maxRow = Math.max(maxRow, rowEdge[mri]);
      var thresholdX = colEdge.length ? Math.max(1000, Math.floor(maxCol * 0.1)) : 0;
      var thresholdY = rowEdge.length ? Math.max(1000, Math.floor(maxRow * 0.1)) : 0;
      var minX = -1, maxX = -1, minY = -1, maxY = -1;
      for (var xi = 0; xi < colEdge.length; xi++) {
        if (colEdge[xi] >= thresholdX) { if (minX < 0) minX = xi; maxX = xi; }
      }
      for (var yi = 0; yi < rowEdge.length; yi++) {
        if (rowEdge[yi] >= thresholdY) { if (minY < 0) minY = yi; maxY = yi; }
      }
      if (maxX - minX + 1 >= 5) iconCx = bx + Math.trunc((minX + maxX) / 2);
      if (maxY - minY + 1 >= 5) {
        var centreY = Math.trunc((minY + maxY) / 2);
        if (0.25 * bHeight <= centreY && centreY <= 0.75 * bHeight) iconCy = by + centreY;
        else iconCy = defaultIconCy;
      } else iconCy = defaultIconCy;

      var iconSize = pyRound(Math.min(bWidth, bHeight) * 0.86);
      var ix1 = Math.max(0, iconCx - Math.floor(iconSize / 2));
      var iy1 = Math.max(0, iconCy - Math.floor(iconSize / 2));
      var ix2 = Math.min(wImg, ix1 + iconSize);
      var iy2 = Math.min(hImg, iy1 + iconSize);
      cardCrop.delete();
      if (ix2 <= ix1 || iy2 <= iy1) continue;
      var iconCrop = screenshot.roi({ x: ix1, y: iy1, width: ix2 - ix1, height: iy2 - iy1 });
      var starBottom = Math.min(hImg, by + pyRound(bHeight * 1.05));
      var starCrop = screenshot.roi({ x: bx, y: by, width: bWidth, height: starBottom - by });
      var stars = estimateStars(cv, starCrop, bHeight);
      starCrop.delete();
      detected.push({
        box: [bx, by, bWidth, bHeight],
        quality: classified.quality,
        quality_confidence: classified.confidence,
        stars: stars,
        icon_crop: iconCrop,
        icon_region: [iconCx, iconCy, iconSize]
      });
    }

    detected.sort(function (a, b) {
      if (b.quality_confidence !== a.quality_confidence) return b.quality_confidence - a.quality_confidence;
      return b.box[2] * b.box[3] - a.box[2] * a.box[3];
    });
    var kept = [];
    for (var ki = 0; ki < detected.length; ki++) {
      var item = detected[ki];
      var overlaps = false;
      for (var kj = 0; kj < kept.length; kj++) {
        if (iou(item.box, kept[kj].box) > NMS_IOU_THRESHOLD) { overlaps = true; break; }
      }
      if (!overlaps) kept.push(item);
      else item.icon_crop.delete();
    }
    if (!kept.length) return [];

    var medianWidth = median(kept.map(function (card) { return card.box[2]; }));
    var filtered = [];
    for (var fi = 0; fi < kept.length; fi++) {
      if (kept[fi].box[2] >= medianWidth * MIN_CARD_WIDTH_RATIO) filtered.push(kept[fi]);
      else kept[fi].icon_crop.delete();
    }
    kept = filtered;
    if (!kept.length) return [];
    var medianHeight = median(kept.map(function (card) { return card.box[3]; }));

    for (var oi = 0; oi < kept.length; oi++) {
      var card = kept[oi];
      var ob = card.box;
      if (ob[3] <= medianHeight * OVERSIZED_CARD_RATIO) continue;
      var defaultBottom = Math.min(hImg, ob[1] + pyRound(ob[3] * 1.05));
      var defaultCrop = screenshot.roi({ x: ob[0], y: ob[1], width: ob[2], height: defaultBottom - ob[1] });
      var defaultBlobs = starBlobs(cv, defaultCrop, ob[3]);
      defaultCrop.delete();
      if (defaultBlobs && defaultBlobs.yellow.length) continue;
      var typicalHeight = pyRound(medianHeight);
      var typicalBottom = Math.min(hImg, ob[1] + pyRound(typicalHeight * 1.05));
      var typicalCrop = screenshot.roi({ x: ob[0], y: ob[1], width: ob[2], height: typicalBottom - ob[1] });
      card.stars = Math.max(card.stars, estimateStars(cv, typicalCrop, typicalHeight));
      typicalCrop.delete();
    }

    var rows = groupIntoRows(kept, medianHeight);
    var ordered = [];
    for (var ri = 0; ri < rows.length; ri++) ordered = ordered.concat(rows[ri]);
    return ordered;
  }

  function fallbackSlots(cv, screenshot) {
    var hImg = screenshot.rows;
    var wImg = screenshot.cols;
    var scaleX = wImg / REFERENCE_WIDTH;
    var scaleY = hImg / REFERENCE_HEIGHT;
    var size = pyRound(FALLBACK_CARD_SIZE * Math.min(scaleX, scaleY));
    var cards = [];
    for (var i = 0; i < FALLBACK_SLOTS.length; i++) {
      var cx = pyRound(FALLBACK_SLOTS[i][0] * scaleX);
      var cy = pyRound(FALLBACK_SLOTS[i][1] * scaleY);
      var x1 = Math.max(0, cx - Math.floor(size / 2));
      var y1 = Math.max(0, cy - Math.floor(size / 2));
      var x2 = Math.min(wImg, cx + Math.floor(size / 2));
      var y2 = Math.min(hImg, cy + Math.floor(size / 2));
      if (x2 <= x1 || y2 <= y1) continue;
      var crop = screenshot.roi({ x: x1, y: y1, width: x2 - x1, height: y2 - y1 });
      var classified = classifyQuality(cv, crop);
      if (!classified.quality) { crop.delete(); continue; }
      var cardH = pyRound(size * 1.20);
      var sx1 = Math.max(0, cx - Math.floor(cardH / 2));
      var sx2 = Math.min(wImg, cx + Math.floor(cardH / 2));
      var sy1 = Math.max(0, cy - pyRound(cardH * 0.43));
      var sy2 = Math.min(hImg, cy + pyRound(cardH * 0.62));
      var starCrop = screenshot.roi({ x: sx1, y: sy1, width: sx2 - sx1, height: sy2 - sy1 });
      var stars = estimateStars(cv, starCrop, cardH);
      starCrop.delete();
      cards.push({
        box: [x1, y1, x2 - x1, y2 - y1],
        quality: classified.quality,
        quality_confidence: classified.confidence,
        stars: stars,
        icon_crop: crop
      });
    }
    return cards;
  }

  function clusterCenters(values, threshold) {
    var sorted = values.slice().sort(function (a, b) { return a - b; });
    var clusters = [];
    for (var i = 0; i < sorted.length; i++) {
      var value = sorted[i];
      if (!clusters.length || value - clusters[clusters.length - 1][clusters[clusters.length - 1].length - 1] > threshold) {
        clusters.push([value]);
      } else {
        clusters[clusters.length - 1].push(value);
      }
    }
    return clusters.map(function (cluster) {
      var sum = 0;
      for (var i = 0; i < cluster.length; i++) sum += cluster[i];
      return sum / cluster.length;
    });
  }

  function detectSlots(cv, screenshot) {
    var cards = detectCards(cv, screenshot);
    var mode = 'auto';
    if (!cards.length) {
      cards = fallbackSlots(cv, screenshot);
      mode = 'fallback';
    }
    for (var i = 0; i < cards.length; i++) cards[i].empty = false;
    if (!cards.length) return { slots: [], mode: mode, layout: [] };

    var medianWidth = median(cards.map(function (card) { return card.box[2]; }));
    var medianHeight = median(cards.map(function (card) { return card.box[3]; }));
    var rows = groupIntoRows(cards, medianHeight);
    var columnCenters = clusterCenters(
      cards.map(function (card) { return boxCenterX(card.box); }),
      Math.max(40.0, medianWidth * 0.5)
    );

    var slots = [];
    var layout = [];
    var slotNumber = 0;
    for (var r = 0; r < rows.length; r++) {
      var row = rows[r];
      var byColumn = {};
      for (var c = 0; c < row.length; c++) {
        var card = row[c];
        var centerX = boxCenterX(card.box);
        var bestIndex = 0;
        var bestDistance = Infinity;
        for (var ci = 0; ci < columnCenters.length; ci++) {
          var distance = Math.abs(centerX - columnCenters[ci]);
          if (distance < bestDistance) { bestDistance = distance; bestIndex = ci; }
        }
        byColumn[bestIndex] = card;
      }
      var top = Infinity;
      for (var t = 0; t < row.length; t++) top = Math.min(top, row[t].box[1]);
      var rowNumbers = [];
      for (var col = 0; col < columnCenters.length; col++) {
        slotNumber++;
        if (Object.prototype.hasOwnProperty.call(byColumn, col)) {
          var matched = byColumn[col];
          matched.empty = false;
          matched.slot = slotNumber;
          slots.push(matched);
        } else {
          slots.push({
            box: [
              pyRound(columnCenters[col] - medianWidth / 2),
              pyRound(top),
              pyRound(medianWidth),
              pyRound(medianHeight)
            ],
            quality: null,
            quality_confidence: 0.0,
            stars: 0,
            icon_crop: null,
            empty: true,
            slot: slotNumber
          });
        }
        rowNumbers.push(slotNumber);
      }
      layout.push(rowNumbers);
    }
    return { slots: slots, mode: mode, layout: layout };
  }

  /* ------------------------------------------------------------------ */
  /* Feature preparation and template matching                           */
  /* ------------------------------------------------------------------ */

  function gradientMagnitude(cv, gray) {
    var gx = new cv.Mat();
    var gy = new cv.Mat();
    var mag = new cv.Mat();
    cv.Sobel(gray, gx, cv.CV_32F, 1, 0, 3);
    cv.Sobel(gray, gy, cv.CV_32F, 0, 1, 3);
    cv.magnitude(gx, gy, mag);
    gx.delete(); gy.delete();
    return mag;
  }

  function prepareSlotFeatures(cv, orb, iconCrop) {
    var bgr = new cv.Mat();
    cv.resize(iconCrop, bgr, { width: SLOT_NORM, height: SLOT_NORM }, 0, 0, cv.INTER_AREA);
    var gray = new cv.Mat();
    cv.cvtColor(bgr, gray, cv.COLOR_BGR2GRAY);
    var grad = gradientMagnitude(cv, gray);
    var hsv = new cv.Mat();
    cv.cvtColor(bgr, hsv, cv.COLOR_BGR2HSV);
    var keypoints = new cv.KeyPointVector();
    var desc = new cv.Mat();
    orb.detectAndCompute(gray, new cv.Mat(), keypoints, desc);
    return { bgr: bgr, gray: gray, grad: grad, hsv: hsv, desc: desc, keypoints: keypoints };
  }

  function disposeSlotFeatures(features) {
    if (!features) return;
    ['bgr', 'gray', 'grad', 'hsv', 'desc', 'keypoints'].forEach(function (key) {
      if (features[key] && typeof features[key].delete === 'function') features[key].delete();
    });
  }

  function resizeIcon(cv, iconBgra, targetMax) {
    var ih = iconBgra.rows;
    var iw = iconBgra.cols;
    var scale = targetMax / Math.max(ih, iw);
    var nw = Math.max(8, pyRound(iw * scale));
    var nh = Math.max(8, pyRound(ih * scale));
    var resized = new cv.Mat();
    cv.resize(iconBgra, resized, { width: nw, height: nh }, 0, 0, cv.INTER_AREA);
    var bgr = new cv.Mat();
    cv.cvtColor(resized, bgr, cv.COLOR_BGRA2BGR);
    var alpha = new cv.Mat(nh, nw, cv.CV_8UC1);
    for (var i = 0; i < nh * nw; i++) alpha.data[i] = resized.data[i * 4 + 3];
    resized.delete();
    var gray = new cv.Mat();
    cv.cvtColor(bgr, gray, cv.COLOR_BGR2GRAY);
    var grad = gradientMagnitude(cv, gray);
    gray.delete();
    return { bgr: bgr, grad: grad, alpha: alpha };
  }

  function sanitizeResponse(mat) {
    var data = mat.data32F;
    if (!data) return;
    for (var i = 0; i < data.length; i++) {
      var value = data[i];
      if (!isFinite(value)) data[i] = 0;
    }
  }

  function templateMatchAtScale(cv, slot, iconBgra, targetMax) {
    var sized = resizeIcon(cv, iconBgra, targetMax);
    // Python builds boolean masks (all false outside the alpha core). OpenCV.js
    // Mats are not zero-initialised, so an unwritten mask byte leaks stale heap
    // data and makes masked TM_CCOEFF_NORMED nondeterministic between calls.
    var maskBgr = new cv.Mat(sized.alpha.rows, sized.alpha.cols, cv.CV_8UC1, new cv.Scalar(0, 0, 0, 0));
    var maskEdge = new cv.Mat(sized.alpha.rows, sized.alpha.cols, cv.CV_8UC1, new cv.Scalar(0, 0, 0, 0));
    var bgrPixels = 0;
    var ad = sized.alpha.data;
    for (var i = 0; i < ad.length; i++) {
      maskEdge.data[i] = ad[i] > 80 ? 255 : 0;
      if (ad[i] > 140) { maskBgr.data[i] = 255; bgrPixels++; }
    }
    if (bgrPixels < 25) {
      for (var j = 0; j < ad.length; j++) maskBgr.data[j] = ad[j] > 40 ? 255 : 0;
    }
    var mask3 = new cv.Mat();
    var maskVector = new cv.MatVector();
    maskVector.push_back(maskBgr);
    maskVector.push_back(maskBgr);
    maskVector.push_back(maskBgr);
    cv.merge(maskVector, mask3);
    maskVector.delete();

    var resBgr = new cv.Mat();
    var resEdge = new cv.Mat();
    // Reusing an unallocated result Mat also starts with stale bytes; clear it.
    resBgr.create(slot.bgr.rows - sized.bgr.rows + 1, slot.bgr.cols - sized.bgr.cols + 1, cv.CV_32FC1);
    resBgr.data32F.fill(0);
    resEdge.create(slot.grad.rows - sized.grad.rows + 1, slot.grad.cols - sized.grad.cols + 1, cv.CV_32FC1);
    resEdge.data32F.fill(0);
    var bgrVal = 0, edgeVal = 0;
    var loc = { x: 0, y: 0 };
    try {
      cv.matchTemplate(slot.bgr, sized.bgr, resBgr, cv.TM_CCOEFF_NORMED, mask3);
      sanitizeResponse(resBgr);
      var extBgr = cv.minMaxLoc(resBgr);
      bgrVal = Math.max(0, extBgr.maxVal);
      loc = extBgr.maxLoc;
      cv.matchTemplate(slot.grad, sized.grad, resEdge, cv.TM_CCOEFF_NORMED, maskEdge);
      sanitizeResponse(resEdge);
      edgeVal = Math.max(0, cv.minMaxLoc(resEdge).maxVal);
    } catch (error) {
      // A malformed/transparent icon must not abort the whole screenshot.
      bgrVal = 0; edgeVal = 0;
    }
    resBgr.delete(); resEdge.delete();
    mask3.delete(); maskBgr.delete(); maskEdge.delete();
    sized.grad.delete();
    return { bgrVal: bgrVal, edgeVal: edgeVal, loc: loc, bgr: sized.bgr, alpha: sized.alpha };
  }

  function histCorrelation(cv, patchHsv, templateHsv, coreMask) {
    var images = new cv.MatVector();
    var images2 = new cv.MatVector();
    images.push_back(patchHsv);
    images2.push_back(templateHsv);
    var histPatch = new cv.Mat();
    var histTemplate = new cv.Mat();
    var correlation = 0;
    try {
      cv.calcHist(images, [0, 1], coreMask, histPatch, [18, 8], [0, 180, 0, 256], false);
      cv.calcHist(images2, [0, 1], coreMask, histTemplate, [18, 8], [0, 180, 0, 256], false);
      cv.normalize(histPatch, histPatch, 1, 0, cv.NORM_L2);
      cv.normalize(histTemplate, histTemplate, 1, 0, cv.NORM_L2);
      correlation = cv.compareHist(histPatch, histTemplate, cv.HISTCMP_CORREL);
    } catch (error) {
      correlation = 0;
    } finally {
      images.delete(); images2.delete();
      histPatch.delete(); histTemplate.delete();
    }
    return Math.max(0, correlation);
  }

  function orbBonus(cv, orb, matcher, iconBgra, slotDesc) {
    if (!slotDesc || slotDesc.rows < 2) return 0;
    var gray = new cv.Mat();
    cv.cvtColor(iconBgra, gray, cv.COLOR_BGRA2GRAY);
    var mask = new cv.Mat(iconBgra.rows, iconBgra.cols, cv.CV_8UC1);
    for (var i = 0; i < mask.data.length; i++) {
      mask.data[i] = iconBgra.data[i * 4 + 3] > 0 ? 255 : 0;
    }
    var keypoints = new cv.KeyPointVector();
    var desc = new cv.Mat();
    var norm = 0;
    try {
      orb.detectAndCompute(gray, mask, keypoints, desc);
      if (desc.rows >= 2) {
        var pairs = new cv.DMatchVectorVector();
        matcher.knnMatch(desc, slotDesc, pairs, 2);
        var good = 0;
        for (var p = 0; p < pairs.size(); p++) {
          var pair = pairs.get(p);
          if (pair.size() === 2) {
            var first = pair.get(0);
            var second = pair.get(1);
            if (first.distance < SIFT_RATIO * second.distance) good++;
          }
        }
        norm = Math.min(good, SIFT_FEATURE_CAP) / SIFT_FEATURE_CAP;
      }
    } catch (error) {
      norm = 0;
    } finally {
      gray.delete(); mask.delete(); desc.delete(); keypoints.delete();
    }
    return norm;
  }

  function fineScore(cv, orb, matcher, slot, iconBgra, sizes) {
    var bestScore = 0;
    for (var s = 0; s < sizes.length; s++) {
      var matched = templateMatchAtScale(cv, slot, iconBgra, sizes[s]);
      var colorCorr = 0;
      var coreCount = countNonZeroBytes(matched.alpha.data, 165);
      if (coreCount >= 25) {
        var th = matched.bgr.rows;
        var tw = matched.bgr.cols;
        var patch = slot.hsv.roi({
          x: Math.max(0, Math.min(matched.loc.x, slot.hsv.cols - tw)),
          y: Math.max(0, Math.min(matched.loc.y, slot.hsv.rows - th)),
          width: tw, height: th
        });
        var templHsv = new cv.Mat();
        cv.cvtColor(matched.bgr, templHsv, cv.COLOR_BGR2HSV);
        colorCorr = histCorrelation(cv, patch, templHsv, matched.alpha);
        templHsv.delete();
        patch.delete();
      }
      var combined = MATCH_BGR_WEIGHT * matched.bgrVal +
        MATCH_EDGE_WEIGHT * matched.edgeVal +
        MATCH_COLOR_WEIGHT * colorCorr;
      if (combined > bestScore) bestScore = combined;
      matched.bgr.delete(); matched.alpha.delete();
    }
    // SIFT is unavailable in OpenCV.js; ORB supplies the 12% feature bonus.
    var featureNorm = orbBonus(cv, orb, matcher, iconBgra, slot.desc);
    return round1(100.0 * (MATCH_SCORE_WEIGHT * bestScore + SIFT_SCORE_WEIGHT * featureNorm));
  }

  function rescueSlotFeatures(cv, orb, screenshot, slot) {
    if (!slot.icon_region) return { features: prepareSlotFeatures(cv, orb, slot.icon_crop), side: slot.icon_crop.rows };
    var centerX = slot.icon_region[0];
    var centerY = slot.icon_region[1];
    var size = slot.icon_region[2];
    var side = pyRound(size * RESCUE_CROP_SCALE);
    var padded = new cv.Mat();
    var borderValue = new cv.Scalar(0, 0, 0, 0);
    cv.copyMakeBorder(screenshot, padded, side, side, side, side, cv.BORDER_REPLICATE, borderValue);
    var left = centerX - Math.floor(side / 2) + side;
    var top = centerY - Math.floor(side / 2) + side;
    var crop = padded.roi({
      x: Math.max(0, Math.min(left, padded.cols - side)),
      y: Math.max(0, Math.min(top, padded.rows - side)),
      width: side, height: side
    });
    var features = prepareSlotFeatures(cv, orb, crop);
    crop.delete(); padded.delete();
    return { features: features, side: side };
  }

  // Python's rescue pass scores each icon at sizes derived from the larger
  // screenshot crop, not at the fixed fine-match sizes. Keep that behaviour.
  function rescueCandidateSizes(iconBgra, cropSide) {
    var longest = Math.max(iconBgra.rows, iconBgra.cols);
    var sizes = RESCUE_SCREEN_SCALES.map(function (scale) {
      return Math.min(SLOT_NORM - 4, Math.max(8, pyRound(longest * scale * SLOT_NORM / cropSide)));
    });
    return Array.from(new Set(sizes)).sort(function (a, b) { return a - b; });
  }

  function mergeRankings(first, second) {
    var best = new Map();
    var all = first.concat(second);
    for (var i = 0; i < all.length; i++) {
      var score = all[i][0];
      var relic = all[i][1];
      var key = Number(relic.id);
      var existing = best.get(key);
      if (!existing || score > existing[0]) best.set(key, [score, relic]);
    }
    var ranking = [];
    best.forEach(function (value) { ranking.push(value); });
    ranking.sort(function (a, b) { return b[0] - a[0]; });
    return ranking;
  }

  /* ------------------------------------------------------------------ */
  /* Public API                                                         */
  /* ------------------------------------------------------------------ */

  function createScreenshotRecognizer(options) {
    options = options || {};
    var relics = options.relics;
    if (!Array.isArray(relics)) throw new Error('createScreenshotRecognizer requires a relics array.');

    return {
      recognize: async function (fileBlob, element, onProgress) {
        emitProgress(onProgress, 'opencv', 0, 1, 'Loading OpenCV.js');
        var cvHandle = await loadOpenCV();
        var cv = cvHandle.cv;

        emitProgress(onProgress, 'screenshot', 0, 1, 'Decoding screenshot');
        var imageData = await blobToImageData(fileBlob);
        var rgba = cv.matFromImageData({
          width: imageData.width,
          height: imageData.height,
          data: imageData.data
        });
        var screenshot = new cv.Mat();
        cv.cvtColor(rgba, screenshot, cv.COLOR_RGBA2BGR); // Python cv2 uses BGR.
        rgba.delete();

        var detected = detectSlots(cv, screenshot);
        var slots = detected.slots;
        var layout = detected.layout;
        emitProgress(onProgress, 'cards', slots.length, slots.length, 'Detected ' + slots.length + ' slots (' + detected.mode + ')');

        var activeSlots = slots.filter(function (slot) { return !slot.empty; });
        var candidates = relics.filter(function (relic) {
          if (relic.element !== element) return false;
          if (CANDIDATE_MAX_POOL !== null && relic.pool_id && Number(relic.pool_id) > CANDIDATE_MAX_POOL) return false;
          return true;
        });
        var neededQualities = {};
        activeSlots.forEach(function (slot) { neededQualities[slot.quality] = true; });
        var iconsToLoad = candidates.filter(function (relic) { return neededQualities[relic.quality]; });
        await mapLimit(iconsToLoad, 8, async function (relic, index) {
          try { await getIconMat(cv, relic); } catch (error) { /* missing icons are skipped later */ }
          if (index % 16 === 0) emitProgress(onProgress, 'icons', index + 1, iconsToLoad.length, 'Loading relic icons');
          return true;
        });
        emitProgress(onProgress, 'icons', iconsToLoad.length, iconsToLoad.length, 'Loaded relic icons');

        var orb = new cv.ORB(500);
        var matcher = new cv.BFMatcher(cv.NORM_HAMMING);
        var byQuality = {};
        QUALITIES.forEach(function (quality) {
          byQuality[quality] = candidates.filter(function (relic) { return relic.quality === quality; });
        });

        var slotRankings = new Map();
        for (var si = 0; si < activeSlots.length; si++) {
          var slot = activeSlots[si];
          var features = prepareSlotFeatures(cv, orb, slot.icon_crop);
          var ranking = await scoreCandidates(cv, orb, matcher, features, byQuality[slot.quality] || [], onProgress, si, activeSlots.length);
          var bestScore = ranking.length ? ranking[0][0] : 0;
          if (bestScore < RESCUE_CHECK_BELOW_SCORE) {
            var rescue = rescueSlotFeatures(cv, orb, screenshot, slot);
            var rescued = await scoreCandidates(
              cv, orb, matcher, rescue.features, byQuality[slot.quality] || [],
              onProgress, si, activeSlots.length, function (icon) {
                return rescueCandidateSizes(icon, rescue.side);
              }
            );
            var differentWinner = rescued.length && ranking.length && Number(rescued[0][1].id) !== Number(ranking[0][1].id);
            if (bestScore < RESCUE_BELOW_SCORE || (differentWinner && rescued[0][0] >= bestScore + RESCUE_MARGIN)) {
              ranking = mergeRankings(ranking, rescued);
            }
            disposeSlotFeatures(rescue.features);
          }
          disposeSlotFeatures(features);
          slotRankings.set(slot.slot, { slot: slot, ranking: ranking });
          emitProgress(onProgress, 'slots', si + 1, activeSlots.length, 'Matched slot ' + slot.slot);
        }

        var found = [];
        var used = new Set();
        var order = Array.from(slotRankings.keys()).sort(function (a, b) {
          var ra = slotRankings.get(a).ranking;
          var rb = slotRankings.get(b).ranking;
          var sa = ra.length ? ra[0][0] : 0;
          var sb = rb.length ? rb[0][0] : 0;
          return sb - sa;
        });
        for (var oi = 0; oi < order.length; oi++) {
          var slotNumber = order[oi];
          var entry = slotRankings.get(slotNumber);
          var chosen = null;
          for (var ri = 0; ri < entry.ranking.length; ri++) {
            var id = Number(entry.ranking[ri][1].id);
            if (!used.has(id)) { chosen = entry.ranking[ri]; break; }
          }
          if (!chosen || chosen[0] < DEFAULT_MINIMUM_SCORE) continue;
          used.add(Number(chosen[1].id));
          var alternatives = entry.ranking.slice(0, 5).map(function (alternative) {
            return {
              id: alternative[1].id,
              name: alternative[1].name,
              quality: alternative[1].quality,
              confidence: alternative[0]
            };
          });
          found.push({
            id: chosen[1].id,
            stars: entry.slot.stars,
            name: chosen[1].name,
            quality: chosen[1].quality,
            detected_quality: entry.slot.quality,
            confidence: chosen[0],
            slot: slotNumber,
            alternatives: alternatives
          });
        }
        found.sort(function (a, b) { return a.slot - b.slot; });

        var emptySlotNumbers = slots.filter(function (slot) { return slot.empty; })
          .map(function (slot) { return slot.slot; });
        var bottomRowSlots = layout.length ? layout[layout.length - 1].slice() : [];
        var warnings = [];
        if (layout.length > 1 && bottomRowSlots.length) {
          var byNumber = {};
          slots.forEach(function (slot) { byNumber[slot.slot] = slot; });
          var rowHeights = layout.map(function (row) {
            var heights = row.map(function (number) { return byNumber[number].box[3]; });
            return median(heights);
          });
          var active = slots.filter(function (slot) { return !slot.empty; });
          var overallHeight = active.length ? median(active.map(function (slot) { return slot.box[3]; })) : 0;
          var bottomHeight = rowHeights[rowHeights.length - 1] || 0;
          if (overallHeight > 0 && bottomHeight < BOTTOM_ROW_HEIGHT_RATIO * overallHeight) {
            warnings.push('Star counts for the bottom relic row may be inaccurate.');
          }
        }

        var foundBySlot = {};
        found.forEach(function (item) { foundBySlot[item.slot] = item; });
        var slotRecords = slots.map(function (slot) {
          var number = slot.slot;
          var bottomRowUnreliable = warnings.length > 0;
          var starReliable = !(bottomRowUnreliable && bottomRowSlots.indexOf(number) >= 0);
          if (slot.empty) {
            return {
              slot: number, empty: true, id: null, name: null, quality: null,
              stars: 0, confidence: null, star_reliable: starReliable
            };
          }
          var match = foundBySlot[number];
          if (match) {
            return {
              slot: number, empty: false, recognized: true,
              id: match.id, name: match.name, quality: match.quality,
              stars: match.stars, confidence: match.confidence, star_reliable: starReliable
            };
          }
          return {
            slot: number, empty: false, recognized: false,
            id: null, name: null, quality: slot.quality,
            stars: slot.stars, confidence: null, star_reliable: starReliable
          };
        });

        slots.forEach(function (slot) {
          if (slot.icon_crop && typeof slot.icon_crop.delete === 'function') slot.icon_crop.delete();
        });
        orb.delete();
        matcher.delete();
        screenshot.delete();

        var result = {
          relics: found,
          empty_slot_numbers: emptySlotNumbers,
          slots: slotRecords,
          slot_layout: layout,
          warnings: warnings,
          bottom_row_slots: warnings.length ? bottomRowSlots : []
        };
        emitProgress(onProgress, 'done', 1, 1, 'Recognition complete');
        return result;
      }
    };
  }

  async function scoreCandidates(cv, orb, matcher, features, candidates, onProgress, slotIndex, slotCount, sizesForIcon) {
    var coarseRanking = [];
    for (var i = 0; i < candidates.length; i++) {
      var relic = candidates[i];
      var icon = null;
      try { icon = await getIconMat(cv, relic); } catch (error) { icon = null; }
      if (!icon) continue;
      var coarseScores = [];
      for (var c = 0; c < COARSE_ICON_SIZES.length; c++) {
        var matched = templateMatchAtScale(cv, features, icon, COARSE_ICON_SIZES[c]);
        coarseScores.push(0.60 * matched.bgrVal + 0.40 * matched.edgeVal);
        matched.bgr.delete(); matched.alpha.delete();
      }
      coarseRanking.push([Math.max.apply(null, coarseScores), relic]);
      if (i % 8 === 0) {
        emitProgress(onProgress, 'scoring', i + 1, candidates.length, 'Scoring slot ' + (slotIndex + 1) + '/' + slotCount);
        await yieldToUI();
      }
    }
    coarseRanking.sort(function (a, b) { return b[0] - a[0]; });
    var shortlist = coarseRanking.slice(0, SHORTLIST_LIMIT);
    var finalRanking = [];
    for (var f = 0; f < shortlist.length; f++) {
      var icon = await getIconMat(cv, shortlist[f][1]);
      var sizes = sizesForIcon ? sizesForIcon(icon) : FINE_ICON_SIZES;
      var score = fineScore(cv, orb, matcher, features, icon, sizes);
      finalRanking.push([score, shortlist[f][1]]);
      await yieldToUI();
    }
    finalRanking.sort(function (a, b) { return b[0] - a[0]; });
    return finalRanking;
  }

  root.createScreenshotRecognizer = createScreenshotRecognizer;
  if (typeof module === 'object' && module.exports) {
    module.exports = { createScreenshotRecognizer: createScreenshotRecognizer };
  }
})(typeof window !== 'undefined' ? window : globalThis);
