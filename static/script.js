const managedForms = document.querySelectorAll("[data-loading-text]");

managedForms.forEach((form) => {
    form.addEventListener("submit", () => {
        const submitButton = form.querySelector("button[type='submit']");
        if (!submitButton) {
            return;
        }
        submitButton.textContent = form.dataset.loadingText;
        submitButton.disabled = true;
    });
});

document.querySelectorAll("button, .primary-button, .secondary-button, .ghost-button").forEach((button) => {
    button.addEventListener("pointerdown", () => {
        button.style.transform = "scale(0.985)";
        window.setTimeout(() => {
            button.style.transform = "";
        }, 150);
    });
});

const uploadForm = document.getElementById("uploadForm");
const uploadInput = document.getElementById("video");
const selectVideoButton = document.getElementById("selectVideoButton");
const fileLabel = document.getElementById("fileLabel");
const progressWrapper = document.getElementById("progressWrapper");
const progressFill = document.getElementById("progressFill");
const progressText = document.getElementById("progressText");
const progressStatus = document.getElementById("progressStatus");
const uploadAlerts = document.getElementById("uploadAlerts");
const uploadAlertText = document.getElementById("uploadAlertText");
const uploadDropTarget = document.getElementById("uploadDropTarget");

let uploadInFlight = false;

const setUploadError = (message) => {
    if (!uploadAlerts || !uploadAlertText) {
        return;
    }
    uploadAlerts.hidden = false;
    uploadAlertText.textContent = message;
};

const clearUploadError = () => {
    if (uploadAlerts) {
        uploadAlerts.hidden = true;
    }
};

const setUploadProgress = (percent, message) => {
    if (!progressWrapper || !progressFill || !progressText || !progressStatus) {
        return;
    }
    progressWrapper.hidden = false;
    progressFill.style.width = `${percent}%`;
    progressText.textContent = `${percent}%`;
    progressStatus.textContent = message;
};

const resetUploadTrigger = () => {
    if (selectVideoButton) {
        selectVideoButton.disabled = false;
        selectVideoButton.textContent = "Choose MP4 File";
    }
    uploadInFlight = false;
};

const startUpload = () => {
    if (!uploadForm || !uploadInput || !uploadInput.files.length || uploadInFlight) {
        return;
    }

    const selectedFile = uploadInput.files[0];
    if (!selectedFile.name.toLowerCase().endsWith(".mp4")) {
        setUploadError("Only MP4 videos are accepted.");
        return;
    }

    uploadInFlight = true;
    clearUploadError();

    if (fileLabel) {
        fileLabel.textContent = selectedFile.name;
    }
    if (selectVideoButton) {
        selectVideoButton.disabled = true;
        selectVideoButton.textContent = "Uploading...";
    }

    setUploadProgress(0, "Preparing upload");

    const xhr = new XMLHttpRequest();
    xhr.open("POST", uploadForm.action || window.location.href, true);
    xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");

    xhr.upload.addEventListener("progress", (event) => {
        if (!event.lengthComputable) {
            return;
        }
        const percent = Math.round((event.loaded / event.total) * 100);
        setUploadProgress(percent, percent >= 100 ? "Starting processing" : "Uploading lecture video");
    });

    xhr.addEventListener("load", () => {
        try {
            const payload = JSON.parse(xhr.responseText);
            if (xhr.status >= 400 || !payload.ok) {
                throw new Error(payload.message || "Upload failed.");
            }
            setUploadProgress(100, "Redirecting to processing");
            window.location.href = payload.redirect;
        } catch (error) {
            resetUploadTrigger();
            setUploadProgress(0, "Upload failed");
            setUploadError(error.message);
        }
    });

    xhr.addEventListener("error", () => {
        resetUploadTrigger();
        setUploadProgress(0, "Upload failed");
        setUploadError("Upload failed. Please try again.");
    });

    xhr.send(new FormData(uploadForm));
};

if (selectVideoButton && uploadInput) {
    selectVideoButton.addEventListener("click", () => {
        if (!uploadInFlight) {
            uploadInput.click();
        }
    });
}

if (uploadInput) {
    uploadInput.addEventListener("change", () => {
        if (!uploadInput.files.length) {
            return;
        }
        clearUploadError();
        if (fileLabel) {
            fileLabel.textContent = uploadInput.files[0].name;
        }
        startUpload();
    });
}

if (uploadDropTarget && uploadInput) {
    ["dragenter", "dragover"].forEach((eventName) => {
        uploadDropTarget.addEventListener(eventName, (event) => {
            event.preventDefault();
            uploadDropTarget.classList.add("drag-active");
        });
    });

    ["dragleave", "drop"].forEach((eventName) => {
        uploadDropTarget.addEventListener(eventName, (event) => {
            event.preventDefault();
            const nextTarget = event.relatedTarget;
            if (eventName !== "dragleave" || !nextTarget || !uploadDropTarget.contains(nextTarget)) {
                uploadDropTarget.classList.remove("drag-active");
            }
            if (eventName === "drop" && event.dataTransfer?.files?.length) {
                uploadInput.files = event.dataTransfer.files;
                if (fileLabel) {
                    fileLabel.textContent = event.dataTransfer.files[0].name;
                }
                startUpload();
            }
        });
    });
}

const processingShell = document.querySelector(".processing-card");
const processingStageText = document.getElementById("processingStageText");
const processingAlert = document.getElementById("processingAlert");
const processingAlertText = document.getElementById("processingAlertText");
const processingActions = document.getElementById("processingActions");
const processingSteps = Array.from(document.querySelectorAll("[data-step]"));
const processingProgressFill = document.getElementById("processingProgressFill");
const processingProgressText = document.getElementById("processingProgressText");
const processingOrder = ["extract", "transcribe", "clean", "summary", "quiz", "pdf"];
const processingProgressByStep = {
    extract: 15,
    transcribe: 35,
    clean: 52,
    summary: 68,
    quiz: 84,
    pdf: 94,
};

const setProcessingProgress = (percent, label) => {
    const safePercent = Math.max(0, Math.min(100, Number(percent) || 0));
    if (processingProgressFill) {
        processingProgressFill.style.width = `${safePercent}%`;
    }
    if (processingProgressText) {
        processingProgressText.textContent = label || `${safePercent}%`;
    }
};

const activateProcessingStep = (stageText = "") => {
    const normalizedStage = stageText.toLowerCase();
    let activeKey = "extract";

    if (normalizedStage.includes("transcrib") || normalizedStage.includes("whisper")) {
        activeKey = "transcribe";
    } else if (normalizedStage.includes("clean")) {
        activeKey = "clean";
    } else if (normalizedStage.includes("summary")) {
        activeKey = "summary";
    } else if (normalizedStage.includes("quiz") || normalizedStage.includes("mcq")) {
        activeKey = "quiz";
    } else if (normalizedStage.includes("pdf")) {
        activeKey = "pdf";
    }

    const activeIndex = processingOrder.indexOf(activeKey);
    processingSteps.forEach((step) => {
        const stepIndex = processingOrder.indexOf(step.dataset.step);
        step.classList.toggle("active", step.dataset.step === activeKey);
        step.classList.toggle("completed", stepIndex > -1 && stepIndex < activeIndex);
    });
    setProcessingProgress(processingProgressByStep[activeKey] || 8, `${processingProgressByStep[activeKey] || 8}%`);
};

if (processingShell) {
    const lectureId = processingShell.dataset.lectureId;
    activateProcessingStep(processingStageText?.textContent || "");
    if (processingShell.dataset.initialStatus === "Failed") {
        setProcessingProgress(100, "Failed");
    }

    const pollStatus = window.setInterval(async () => {
        try {
            const response = await fetch(`/lecture/${lectureId}/status`, {
                headers: { "X-Requested-With": "XMLHttpRequest" },
            });
            const payload = await response.json();
            if (!payload.ok) {
                throw new Error(payload.message || "Status check failed.");
            }

            if (processingStageText) {
                processingStageText.textContent = payload.stage || "Processing";
            }
            activateProcessingStep(payload.stage || "");
            setProcessingProgress(payload.progress || 0, `${payload.progress || 0}%`);

            if (payload.status === "Processed" && payload.redirect) {
                window.clearInterval(pollStatus);
                setProcessingProgress(100, "100%");
                window.location.href = payload.redirect;
                return;
            }

            if (payload.status === "Failed") {
                window.clearInterval(pollStatus);
                if (processingAlert && processingAlertText) {
                    processingAlert.hidden = false;
                    processingAlertText.textContent = payload.error_message || "Processing failed.";
                }
                if (processingActions) {
                    processingActions.hidden = false;
                }
                setProcessingProgress(100, "Failed");
                processingSteps.forEach((step) => step.classList.remove("active"));
            }
        } catch (_error) {
            window.clearInterval(pollStatus);
            if (processingAlert && processingAlertText) {
                processingAlert.hidden = false;
                processingAlertText.textContent = "Unable to track processing right now.";
            }
            if (processingActions) {
                processingActions.hidden = false;
            }
            setProcessingProgress(100, "Unavailable");
        }
    }, 1700);
}

const resultTabs = Array.from(document.querySelectorAll("[data-tab-target]"));
const resultPanels = Array.from(document.querySelectorAll("[data-tab-panel]"));

if (resultTabs.length && resultPanels.length) {
    resultTabs.forEach((tab) => {
        tab.addEventListener("click", () => {
            const target = tab.dataset.tabTarget;
            resultTabs.forEach((item) => item.classList.toggle("is-active", item === tab));
            resultPanels.forEach((panel) => {
                panel.classList.toggle("is-active", panel.dataset.tabPanel === target);
            });
        });
    });
}

document.querySelectorAll("[data-quiz-card]").forEach((card) => {
    const optionButtons = Array.from(card.querySelectorAll("[data-quiz-option]"));
    const submitButton = card.querySelector("[data-quiz-submit]");
    const feedback = card.querySelector("[data-quiz-feedback]");
    const answerId = card.dataset.answer;
    const answerText = card.dataset.answerText;
    let selectedOptionId = "";
    let answered = false;

    optionButtons.forEach((button) => {
        button.addEventListener("click", () => {
            if (answered) {
                return;
            }

            selectedOptionId = button.dataset.optionId || "";
            optionButtons.forEach((item) => {
                item.classList.toggle("is-selected", item === button);
            });

            if (submitButton) {
                submitButton.disabled = !selectedOptionId;
            }

            if (feedback) {
                feedback.hidden = true;
                feedback.textContent = "";
                feedback.classList.remove("is-correct", "is-incorrect");
            }
        });
    });

    submitButton?.addEventListener("click", () => {
        if (answered || !selectedOptionId) {
            return;
        }

        answered = true;
        const isCorrect = selectedOptionId === answerId;

        optionButtons.forEach((button) => {
            const optionId = button.dataset.optionId || "";
            button.classList.add("is-locked");
            if (optionId === answerId) {
                button.classList.add("is-correct");
            }
            if (optionId === selectedOptionId && optionId !== answerId) {
                button.classList.add("is-incorrect");
            }
        });

        if (feedback) {
            feedback.hidden = false;
            feedback.classList.toggle("is-correct", isCorrect);
            feedback.classList.toggle("is-incorrect", !isCorrect);
            feedback.textContent = isCorrect
                ? "Correct. Nice work."
                : `Incorrect. Correct answer: ${answerId}. ${answerText}`;
        }

        submitButton.disabled = true;
        submitButton.textContent = "Answer Checked";
    });
});
