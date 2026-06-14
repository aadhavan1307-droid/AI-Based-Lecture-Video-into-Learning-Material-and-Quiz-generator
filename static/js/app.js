document.addEventListener('DOMContentLoaded', () => {
  initUploadForm();
  initProcessingPoller();
  initTabs();
  initQuiz();
});

// ============ UPLOAD FORM ============
function initUploadForm() {
  const videoInput = document.getElementById('videoInput');
  const fileName = document.getElementById('fileName');
  const uploadForm = document.getElementById('uploadForm');
  const submitBtn = document.getElementById('submitBtn');
  const uploadLoader = document.getElementById('uploadLoader');
  const uploadError = document.getElementById('uploadError');
  const uploadErrorText = document.getElementById('uploadErrorText');

  if (!uploadForm) return;

  // File selection display
  videoInput.addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) {
      const file = e.target.files[0];
      fileName.textContent = file.name;
      uploadError.classList.add('hidden');
    }
  });

  // Form submission
  uploadForm.addEventListener('submit', async (e) => {
    e.preventDefault();

    if (!videoInput.files || !videoInput.files[0]) {
      showUploadError('Please select an MP4 file');
      return;
    }

    const file = videoInput.files[0];
    if (file.type !== 'video/mp4' && !file.name.toLowerCase().endsWith('.mp4')) {
      showUploadError('Only MP4 files are supported');
      return;
    }

    // Show loading
    submitBtn.disabled = true;
    uploadLoader.classList.remove('hidden');
    uploadError.classList.add('hidden');

    const formData = new FormData();
    formData.append('video', file);

    try {
      const response = await fetch('/upload', {
        method: 'POST',
        body: formData,
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.message || 'Upload failed');
      }

      if (data.ok && data.redirect) {
        window.location.href = data.redirect;
        return;
      }

      throw new Error(data.message || 'Unexpected response');
    } catch (error) {
      showUploadError(error.message || 'Upload failed. Please try again.');
      submitBtn.disabled = false;
      uploadLoader.classList.add('hidden');
    }
  });

  function showUploadError(msg) {
    if (uploadErrorText) {
      uploadErrorText.textContent = msg;
    }
    uploadError.classList.remove('hidden');
  }
}

// ============ PROCESSING POLLER ============
function initProcessingPoller() {
  const root = document.querySelector('[data-processing-root]');
  if (!root) return;

  const lectureId = root.dataset.lectureId;
  const statusLabel = document.getElementById('processing-status');
  const progressBar = document.getElementById('processing-progress-bar');
  const progressLabel = document.getElementById('processing-progress-label');
  const errorBox = document.getElementById('processing-error');
  const spinner = document.getElementById('processing-spinner');
  const retryForm = document.getElementById('retry-form');
  const resultLink = document.getElementById('result-link');
  const stepCards = Array.from(document.querySelectorAll('[data-stage-name]'));

  const poll = async () => {
    try {
      const response = await fetch(`/lecture/${lectureId}/status`, {
        cache: 'no-store',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      });
      const payload = await response.json();

      if (!response.ok || !payload.ok) {
        showProcessingError(errorBox, payload.message || 'Status check failed');
        return;
      }

      // Update UI
      statusLabel.textContent = payload.stage;
      progressBar.style.width = `${payload.progress}%`;
      progressLabel.textContent = `${payload.progress}%`;
      updateStepCards(stepCards, payload.stage, payload.status);

      if (payload.status === 'Failed') {
        showProcessingError(errorBox, payload.error_message || 'Processing failed');
        spinner.classList.add('hidden');
        if (retryForm) retryForm.classList.remove('hidden');
        if (resultLink) resultLink.classList.add('hidden');
        return;
      }

      if (payload.status === 'Processed') {
        spinner.classList.add('hidden');
        if (retryForm) retryForm.classList.add('hidden');
        if (resultLink) resultLink.classList.remove('hidden');
        // Auto redirect after 2 seconds
        setTimeout(() => {
          window.location.href = payload.redirect;
        }, 2000);
        return;
      }

      // Keep polling
      spinner.classList.remove('hidden');
      if (retryForm) retryForm.classList.add('hidden');
      setTimeout(poll, 2000);
    } catch (error) {
      showProcessingError(errorBox, 'Connection error. Retrying...');
      setTimeout(poll, 3000);
    }
  };

  poll();

  function showProcessingError(element, message) {
    if (!element) return;
    element.textContent = message;
    element.classList.remove('hidden');
  }
}

function updateStepCards(stepCards, stage, status) {
  const currentIndex = stepCards.findIndex((card) => card.dataset.stageName === stage);
  stepCards.forEach((card, index) => {
    const badge = card.firstElementChild;
    card.classList.remove('border-emerald-300/30', 'bg-emerald-400/10', 'border-cyan-300/40', 'bg-cyan-400/10');
    badge.classList.remove('border-emerald-300/30', 'bg-emerald-400/10', 'text-emerald-100', 'border-cyan-300/40', 'bg-cyan-400/10', 'text-cyan-100');

    if (status === 'Processed' || (currentIndex !== -1 && index < currentIndex)) {
      card.classList.add('border-emerald-300/30', 'bg-emerald-400/10');
      badge.classList.add('border-emerald-300/30', 'bg-emerald-400/10', 'text-emerald-100');
    } else if ((currentIndex !== -1 && index === currentIndex) || (currentIndex === -1 && status === 'Processing' && index === stepCards.length - 1)) {
      card.classList.add('border-cyan-300/40', 'bg-cyan-400/10');
      badge.classList.add('border-cyan-300/40', 'bg-cyan-400/10', 'text-cyan-100');
    }
  });
}

function initTabs() {
  const groups = Array.from(document.querySelectorAll('[data-tabs]'));
  groups.forEach((group) => {
    const buttons = Array.from(group.querySelectorAll('[data-tab-target]'));
    const panels = Array.from(document.querySelectorAll('[data-tab-panel]'));
    buttons.forEach((button) => {
      button.addEventListener('click', () => {
        const target = button.dataset.tabTarget;
        buttons.forEach((item) => setTabButtonState(item, item === button));
        panels.forEach((panel) => {
          panel.classList.toggle('hidden', panel.dataset.tabPanel !== target);
        });
      });
    });
  });
}

function setTabButtonState(button, active) {
  button.classList.toggle('border-cyan-300/25', active);
  button.classList.toggle('bg-cyan-400/10', active);
  button.classList.toggle('text-cyan-100', active);
  button.classList.toggle('border-white/10', !active);
  button.classList.toggle('bg-white/5', !active);
  button.classList.toggle('text-slate-200', !active);
}

function initQuiz() {
  const cards = Array.from(document.querySelectorAll('[data-quiz-card]'));
  if (cards.length === 0) return;

  const quizContainer = document.querySelector('[data-quiz-container]');
  const lectureId = quizContainer?.dataset.lectureId;
  let quizAnswers = [];
  let quizScore = 0;

  cards.forEach((card, cardIndex) => {
    const options = Array.from(card.querySelectorAll('[data-option-id]'));
    const checkButton = card.querySelector('[data-check-answer]');
    const feedback = card.querySelector('[data-quiz-feedback]');
    let selected = null;

    options.forEach((option) => {
      option.addEventListener('click', () => {
        selected = option.dataset.optionId;
        feedback.className = 'hidden text-sm font-medium';
        feedback.textContent = '';
        options.forEach((item) => resetQuizOption(item));
        option.classList.add('border-cyan-300/40', 'bg-cyan-400/10');
        option.firstElementChild.classList.add('border-cyan-300/40', 'bg-cyan-400/10', 'text-cyan-100');
        option.setAttribute('aria-pressed', 'true');
      });
    });

    checkButton.addEventListener('click', () => {
      if (!selected) {
        feedback.textContent = 'Select an option first.';
        feedback.className = 'text-sm font-medium text-amber-200';
        return;
      }

      const answer = card.dataset.answer;
      const isCorrect = selected === answer;
      
      options.forEach((item) => {
        const id = item.dataset.optionId;
        if (id === answer) {
          item.classList.add('border-emerald-300/40', 'bg-emerald-400/10');
          item.firstElementChild.classList.add('border-emerald-300/40', 'bg-emerald-400/10', 'text-emerald-100');
        } else if (id === selected) {
          item.classList.add('border-rose-300/40', 'bg-rose-400/10');
          item.firstElementChild.classList.add('border-rose-300/40', 'bg-rose-400/10', 'text-rose-100');
        }
      });

      if (isCorrect) {
        feedback.textContent = 'Correct answer.';
        feedback.className = 'text-sm font-medium text-emerald-200';
        if (!quizAnswers[cardIndex] || !quizAnswers[cardIndex].correct) {
          quizScore += 1;
          if (!quizAnswers[cardIndex]) {
            quizAnswers[cardIndex] = {};
          }
          quizAnswers[cardIndex].correct = true;
        }
      } else {
        feedback.textContent = `Incorrect. The correct option is ${answer}.`;
        feedback.className = 'text-sm font-medium text-rose-200';
        if (!quizAnswers[cardIndex]) {
          quizAnswers[cardIndex] = {};
        }
        quizAnswers[cardIndex].correct = false;
      }
      
      quizAnswers[cardIndex].selected = selected;
      quizAnswers[cardIndex].question_index = cardIndex;
      
      checkButton.disabled = true;
      checkButton.textContent = 'Answered';
      checkButton.classList.add('opacity-50');
      
      updateQuizScore();
    });
  });

  function updateQuizScore() {
    const scoreDisplay = document.getElementById('quiz-score-display');
    if (scoreDisplay) {
      scoreDisplay.textContent = `Score: ${quizScore}/${cards.length}`;
    }
  }

  const submitButton = document.getElementById('submit-quiz-button');
  if (submitButton && lectureId) {
    submitButton.addEventListener('click', async () => {
      const unanswered = cards.length - quizAnswers.length;
      if (unanswered > 0) {
        alert(`Please answer all questions. ${unanswered} question(s) remaining.`);
        return;
      }

      submitButton.disabled = true;
      submitButton.textContent = 'Submitting...';

      try {
        const response = await fetch(`/lecture/${lectureId}/quiz/submit`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
          },
          body: JSON.stringify({
            score: quizScore,
            total_questions: cards.length,
            answers: quizAnswers,
          }),
        });

        const payload = await response.json();
        if (!response.ok || !payload.ok) {
          throw new Error(payload.message || 'Failed to submit quiz.');
        }

        alert(`Quiz submitted! Score: ${payload.score}/${payload.total_questions} (${payload.percentage.toFixed(2)}%)`);
        submitButton.textContent = 'View Report Card';
        submitButton.href = `/lecture/${lectureId}/report`;
        submitButton.classList.remove('cursor-not-allowed');
        window.location.href = `/lecture/${lectureId}/report`;
      } catch (error) {
        alert('Error submitting quiz: ' + (error.message || 'Unknown error'));
        submitButton.disabled = false;
        submitButton.textContent = 'Submit Quiz';
      }
    });
  }
}

function resetQuizOption(option) {
  option.classList.remove('border-cyan-300/40', 'bg-cyan-400/10', 'border-emerald-300/40', 'bg-emerald-400/10', 'border-rose-300/40', 'bg-rose-400/10');
  option.firstElementChild.classList.remove('border-cyan-300/40', 'bg-cyan-400/10', 'text-cyan-100', 'border-emerald-300/40', 'bg-emerald-400/10', 'text-emerald-100', 'border-rose-300/40', 'bg-rose-400/10', 'text-rose-100');
  option.setAttribute('aria-pressed', 'false');
}

function showError(element, message) {
  if (!element) return;
  element.textContent = message;
  element.classList.remove('hidden');
}

function hide(element) {
  if (!element) return;
  element.classList.add('hidden');
}
