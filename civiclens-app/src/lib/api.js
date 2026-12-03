/**
 * CivicLens — API Client Helper (Phase 4)
 * Connects the React Native mobile app to the FastAPI backend service.
 */

import { Platform } from 'react-native';
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import { supabase } from './supabase';

async function authHeaders() {
  const { data } = await supabase.auth.getSession();
  if (!data.session) throw new Error('Sign in again to continue.');
  return { Authorization: `Bearer ${data.session.access_token}` };
}

function getDeviceFingerprint() {
  const parts = [
    Platform.OS,
    Device.brand || 'unknown',
    Device.modelId || Device.modelName || 'device',
    Device.osBuildId || Device.osInternalBuildId || 'build',
  ];
  return parts.join('|').slice(0, 128);
}

function parseUploadError(raw, fallback) {
  if (!raw) return fallback;
  try {
    const parsed = JSON.parse(raw);
    if (parsed?.detail) return String(parsed.detail);
  } catch (_) {}
  return raw;
}

async function parseErrorDetail(response, fallback) {
  try {
    const raw = await response.text();
    return parseUploadError(raw, fallback);
  } catch (_) {
    return fallback;
  }
}

// Resolve appropriate API host dynamically
const ENV_API_URL = process.env.EXPO_PUBLIC_API_URL;

/** Default network timeout in ms — prevents infinite hangs when backend is unreachable */
const API_TIMEOUT_MS = 8000;

export function getApiBaseUrl() {
  // If configured explicitly in environment variable
  if (ENV_API_URL && ENV_API_URL.trim().length > 0) {
    const url = ENV_API_URL.replace(/\/+$/, '');
    console.log('[CivicLens API] Using env var →', url);
    return url;
  }

  // If running in development via Expo Go / Metro over LAN, grab the Metro server host IP
  const metroHost = Constants.expoConfig?.hostUri?.split(':')[0];
  if (metroHost && !metroHost.endsWith('.exp.direct') && !metroHost.endsWith('.expo.dev')) {
    const url = `http://${metroHost}:8000`;
    console.log('[CivicLens API] Using Metro host →', url);
    return url;
  }

  // 3. Platform-specific fallbacks
  if (Platform.OS === 'android') {
    console.log('[CivicLens API] Using Android emulator loopback');
    return 'http://10.0.2.2:8000';
  }
  if (Platform.OS === 'web') {
    console.log('[CivicLens API] Using localhost (web)');
    return 'http://localhost:8000';
  }
  console.log('[CivicLens API] Using hardcoded fallback IP');
  return 'http://172.16.212.212:8000'; // Fallback local IP
}

/**
 * Wrapper around fetch() with an AbortController-based timeout.
 * Prevents the app from hanging when the FastAPI backend is unreachable.
 */
async function fetchWithTimeout(url, options = {}, timeoutMs = API_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
    });
    return response;
  } catch (err) {
    if (err.name === 'AbortError') {
      throw new Error(`Request timed out after ${timeoutMs}ms: ${url}`);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

import * as FileSystem from 'expo-file-system/legacy';

/**
 * Submit a complaint with live captured photo, GPS coordinates, and description
 * to POST /api/complaints.
 * Uses FileSystem.uploadAsync on native to prevent 'Unsupported FormDataPart' errors.
 */
export async function submitComplaintToBackend({ photoUri, latitude, longitude, description }) {
  const baseUrl = getApiBaseUrl();
  const uploadUrl = `${baseUrl}/api/complaints`;

  const parameters = {
    latitude: String(latitude ?? 30.3560),
    longitude: String(longitude ?? 76.3570),
  };
  if (description && description.trim().length > 0) {
    parameters.description = description.trim();
  }

  // On Web platform, use standard browser fetch + Blob
  if (Platform.OS === 'web') {
    const formData = new FormData();
    const blobResp = await fetch(photoUri);
    const blob = await blobResp.blob();
    formData.append('photo', blob, 'complaint.jpg');
    formData.append('latitude', parameters.latitude);
    formData.append('longitude', parameters.longitude);
    if (parameters.description) {
      formData.append('description', parameters.description);
    }

    const response = await fetchWithTimeout(uploadUrl, {
      method: 'POST',
      body: formData,
      headers: {
        Accept: 'application/json',
        'X-Device-Fingerprint': getDeviceFingerprint(),
        ...(await authHeaders()),
      },
    });

    if (!response.ok) {
      const errorText = await parseErrorDetail(response, response.statusText);
      throw new Error(`Submission failed (${response.status}): ${errorText}`);
    }

    return await response.json();
  }

  // On iOS / Android native, use Expo FileSystem.uploadAsync
  const response = await FileSystem.uploadAsync(uploadUrl, photoUri, {
    httpMethod: 'POST',
    uploadType: FileSystem.FileSystemUploadType.MULTIPART,
    headers: {
      ...(await authHeaders()),
      'X-Device-Fingerprint': getDeviceFingerprint(),
    },
    fieldName: 'photo',
    parameters,
  });

  if (response.status < 200 || response.status >= 300) {
    const errorText = parseUploadError(response.body, `HTTP ${response.status}`);
    throw new Error(`Submission failed (${response.status}): ${errorText}`);
  }

  return JSON.parse(response.body);
}

/**
 * Fetch detailed complaint with AI insights, ward name, department name, and audit trail.
 */
export async function fetchComplaintDetail(complaintId) {
  const baseUrl = getApiBaseUrl();
  const response = await fetchWithTimeout(`${baseUrl}/api/complaints/${complaintId}`, {
    method: 'GET',
    headers: { Accept: 'application/json', ...(await authHeaders()) },
  });

  if (!response.ok) {
    throw new Error(`Failed to load complaint details (HTTP ${response.status})`);
  }

  return await response.json();
}

/**
 * FR-C7: Citizen confirms resolution of a complaint (Resolved -> Closed).
 */
export async function confirmComplaintResolution(complaintId, notes = '') {
  const baseUrl = getApiBaseUrl();
  const response = await fetchWithTimeout(`${baseUrl}/api/complaints/${complaintId}/confirm`, {
    method: 'POST',
    headers: {
      ...(await authHeaders()),
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify({ notes }),
  });

  if (!response.ok) {
    const errorText = await parseErrorDetail(response, response.statusText);
    throw new Error(`Failed to confirm resolution: ${errorText}`);
  }

  return await response.json();
}

/**
 * FR-C7: Citizen disputes resolution of a complaint (Resolved -> Reopened).
 * Supports optional photo proof.
 */
export async function disputeComplaintResolution(complaintId, { reason, photoUri }) {
  const baseUrl = getApiBaseUrl();
  const url = `${baseUrl}/api/complaints/${complaintId}/dispute`;

  if (photoUri) {
    if (Platform.OS === 'web') {
      const formData = new FormData();
      formData.append('reason', reason);
      const blobResp = await fetch(photoUri);
      const blob = await blobResp.blob();
      formData.append('photo', blob, 'dispute.jpg');

      const response = await fetchWithTimeout(url, {
        method: 'POST',
        body: formData,
        headers: { Accept: 'application/json', ...(await authHeaders()) },
      });
      if (!response.ok) {
        const errorText = await parseErrorDetail(response, response.statusText);
        throw new Error(`Failed to dispute resolution: ${errorText}`);
      }
      return await response.json();
    } else {
      const response = await FileSystem.uploadAsync(url, photoUri, {
        httpMethod: 'POST',
        uploadType: FileSystem.FileSystemUploadType.MULTIPART,
    headers: await authHeaders(),
        fieldName: 'photo',
        parameters: { reason },
      });
      if (response.status < 200 || response.status >= 300) {
        const msg = parseUploadError(response.body, `HTTP ${response.status}`);
        throw new Error(`Failed to dispute resolution: ${msg}`);
      }
      return JSON.parse(response.body);
    }
  }

  // Text-only dispute (no photo attached)
  const formData = new FormData();
  formData.append('reason', reason);
  const response = await fetchWithTimeout(url, {
    method: 'POST',
    body: formData,
    headers: { Accept: 'application/json', ...(await authHeaders()) },
  });

  if (!response.ok) {
    const errorText = await parseErrorDetail(response, response.statusText);
    throw new Error(`Failed to dispute resolution: ${errorText}`);
  }

  return await response.json();
}
