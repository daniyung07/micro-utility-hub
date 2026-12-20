// downloader.js - Handles clear button, CSRF-protected download initiation, polling, and cancellation

document.addEventListener('DOMContentLoaded', () => {
    const clearUrlBtn = document.getElementById('clear-url-btn');
    const urlInput = document.getElementById('media-url-input');

    clearUrlBtn?.addEventListener('click', () => {
        if (!urlInput) return;
        urlInput.value = '';
        urlInput.focus();
    });

    const mainDownloadButton = document.getElementById('main-download-button');
    const qualitySelect = document.getElementById('quality-select');
    const streamDataElement = document.getElementById('stream-data');

    if (!mainDownloadButton || !qualitySelect || !streamDataElement) return;

    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
    let allStreamOptions = [];
    try {
        allStreamOptions = JSON.parse(streamDataElement.textContent);
    } catch (err) {
        console.error('Failed to parse stream options JSON:', err);
        return;
    }

    const progressContainer = document.getElementById('progress-container-main');
    const progressBar = document.getElementById('progress-bar-main');
    const progressStatusText = document.getElementById('progress-status-text');
    const progressPercentBadge = document.getElementById('progress-percent-badge');
    const progressSpeed = document.getElementById('progress-speed');
    const progressEta = document.getElementById('progress-eta');
    const cancelButton = document.getElementById('cancel-main');
    const readyCard = document.getElementById('ready-card-main');
    const readyFilename = document.getElementById('ready-filename-text');
    const finalDownloadBtn = document.getElementById('final-download-btn');
    const errorBanner = document.getElementById('download-error-banner');

    let statusInterval = null;
    let currentTaskKey = null;
    let consecutivePollErrors = 0;

    const showError = (message) => {
        if (!errorBanner) return;
        errorBanner.textContent = message;
        errorBanner.style.display = 'block';
    };

    const clearError = () => {
        if (!errorBanner) return;
        errorBanner.textContent = '';
        errorBanner.style.display = 'none';
    };

    const stopPolling = () => {
        if (statusInterval) {
            clearInterval(statusInterval);
            statusInterval = null;
        }
    };

    const resetControls = () => {
        mainDownloadButton.disabled = false;
        qualitySelect.disabled = false;
        cancelButton.disabled = false;
        currentTaskKey = null;
    };

    mainDownloadButton.addEventListener('click', async () => {
        const selectedOption = allStreamOptions[qualitySelect.value];
        if (!selectedOption || !selectedOption.task_key) {
            showError('Invalid quality selection. Please fetch the video again.');
            return;
        }

        const taskKey = selectedOption.task_key;
        currentTaskKey = taskKey;
        consecutivePollErrors = 0;

        clearError();
        stopPolling();
        mainDownloadButton.disabled = true;
        qualitySelect.disabled = true;
        cancelButton.disabled = false;
        readyCard.style.display = 'none';
        progressContainer.style.display = 'block';
        progressBar.style.width = '0%';
        progressPercentBadge.textContent = '0%';
        progressStatusText.textContent = 'Connecting & starting download...';
        progressSpeed.textContent = '⚡ Speed: Connecting...';
        progressEta.style.display = 'none';

        try {
            const initiateRes = await fetch(`/downloader/initiate/${encodeURIComponent(taskKey)}`, {
                method: 'POST',
                headers: {
                    'X-CSRFToken': csrfToken,
                },
            });
            const initiateData = await initiateRes.json();

            if (!initiateRes.ok || (initiateData.status !== 'started' && initiateData.status !== 'already_running')) {
                throw new Error(initiateData.message || 'Failed to start download.');
            }

            statusInterval = setInterval(async () => {
                try {
                    const statusRes = await fetch(`/downloader/status/${encodeURIComponent(taskKey)}`);
                    if (!statusRes.ok) {
                        throw new Error(`Status check returned ${statusRes.status}`);
                    }
                    consecutivePollErrors = 0;
                    const data = await statusRes.json();
                    const pct = Math.max(0, Math.min(100, Number(data.progress) || 0));

                    progressBar.style.width = `${pct}%`;
                    progressPercentBadge.textContent = `${pct}%`;

                    if (data.status === 'downloading') {
                        progressStatusText.textContent = 'Downloading media stream...';
                        if (data.speed_str) {
                            progressSpeed.textContent = `⚡ Speed: ${data.speed_str}`;
                        }
                        if (data.eta_str) {
                            progressEta.style.display = 'inline-flex';
                            progressEta.textContent = `⏱ ETA: ${data.eta_str}`;
                        } else {
                            progressEta.style.display = 'none';
                        }
                    } else if (data.status === 'merging') {
                        progressStatusText.textContent = 'Multiplexing & finalizing file...';
                        progressSpeed.textContent = '⚡ Merging audio & video tracks';
                        progressEta.style.display = 'none';
                    } else if (data.status === 'complete') {
                        stopPolling();
                        progressBar.style.width = '100%';
                        progressPercentBadge.textContent = '100%';
                        progressStatusText.textContent = 'Download Complete!';
                        progressSpeed.textContent = '✅ Complete';
                        progressEta.style.display = 'none';
                        progressContainer.style.display = 'none';

                        readyCard.style.display = 'block';
                        if (data.download_name) {
                            readyFilename.textContent = `"${data.download_name}" is ready to save.`;
                        }
                        finalDownloadBtn.href = data.download_url;
                        window.location.href = data.download_url;
                        resetControls();
                    } else if (data.status === 'error' || data.status === 'cancelled') {
                        stopPolling();
                        progressContainer.style.display = 'none';
                        showError(
                            data.status === 'cancelled'
                                ? 'Download cancelled.'
                                : `Download failed: ${data.message || 'An error occurred.'}`
                        );
                        resetControls();
                    }
                } catch (pollErr) {
                    consecutivePollErrors += 1;
                    console.error('Polling error:', pollErr);
                    if (consecutivePollErrors >= 5) {
                        stopPolling();
                        progressContainer.style.display = 'none';
                        showError('Lost connection while tracking download progress. Check My Downloads.');
                        resetControls();
                    }
                }
            }, 1200);
        } catch (err) {
            stopPolling();
            progressContainer.style.display = 'none';
            showError(`Download error: ${err.message}`);
            resetControls();
        }
    });

    cancelButton?.addEventListener('click', async () => {
        if (!currentTaskKey) return;
        cancelButton.disabled = true;
        progressStatusText.textContent = 'Cancelling download...';

        try {
            await fetch(`/downloader/cancel/${encodeURIComponent(currentTaskKey)}`, {
                method: 'POST',
                headers: {
                    'X-CSRFToken': csrfToken,
                },
            });
            stopPolling();
            progressContainer.style.display = 'none';
            showError('Download cancelled.');
            resetControls();
        } catch (cancelErr) {
            console.error('Cancel error:', cancelErr);
            cancelButton.disabled = false;
        }
    });
});
