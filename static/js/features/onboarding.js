// onboarding.js — Interactive spotlight onboarding tour for Jellyfin Groupings

const ONBOARDING_DONE_KEY = 'jfg-onboarding-tour-done';
const SPOTLIGHT_PADDING = 8;
const VIEWPORT_MARGIN = 12;

export const TOUR_STEPS = [
    {
        id: 'welcome',
        target: null,
        title: 'Welcome to Jellyfin Groupings',
        body: 'Create virtual Jellyfin libraries without duplicating any media files. Groupings work via lightweight symlinks or native Jellyfin Collections — let us walk you through the workflow in 5 quick steps.',
    },
    {
        id: 'server-settings',
        target: '#config-form',
        title: '1. Connect Jellyfin & Configure Paths',
        body: 'Enter your Jellyfin URL and API Key, then set the Target Path (where symlink folders are created) and Media Paths. Use Test to verify connectivity and Save to unlock the dashboard.',
    },
    {
        id: 'auto-create',
        target: '#auto_create_libraries',
        targetClosest: '.checkbox-group',
        title: '2. Auto-Create Libraries & Covers',
        body: 'Enable Auto-Create Libraries so every synced grouping automatically appears in Jellyfin. For nested names like <code>Movies/Action</code>, the parent library <code>Movies</code> is created automatically with <code>Action</code> as a subfolder.',
    },
    {
        id: 'create-grouping',
        target: '#group-form',
        title: '3. Build Your Groupings',
        body: 'Pick a name (use <code>/</code> for nested folders), choose a filter (Genre, Actor, Studio, Tag, Year, Complex Rules, or external lists like IMDb/Trakt/TMDb/Letterboxd/AniList/MAL), and click <strong>Preview Filter</strong> to check matches before saving.',
    },
    {
        id: 'sync-actions',
        target: '#topbar-sync-btn',
        title: '4. Preview & Sync All',
        body: 'Click <strong>Preview</strong> for a safe dry-run or <strong>Sync All</strong> to create symlinks, register virtual libraries or collections in Jellyfin, and upload custom covers.',
    },
    {
        id: 'automation',
        target: '#scheduler-card',
        title: '5. Automate & Clean Up',
        body: 'Set a cron schedule to keep your groupings fresh automatically, or use <strong>Clean Up</strong> in the topbar whenever you want to remove old folders and libraries. You can replay this tour anytime via the <strong>Tour</strong> button.',
    },
];

let overlayEl = null;
let backdropEl = null;
let spotlightEl = null;
let popoverEl = null;
let currentStepIndex = 0;
let active = false;
let previousFocusEl = null;

function safeGetStorage(key) {
    try {
        return window.localStorage.getItem(key);
    } catch {
        return null;
    }
}

function safeSetStorage(key, value) {
    try {
        window.localStorage.setItem(key, value);
    } catch {
        // Ignore storage errors (private mode / restricted environments)
    }
}

function resolveTarget(step) {
    if (!step.target) return null;
    const el = document.querySelector(step.target);
    if (!el) return null;
    if (step.targetClosest) {
        return el.closest(step.targetClosest) || el;
    }
    return el;
}

function ensureOverlay() {
    if (overlayEl && document.body.contains(overlayEl)) return overlayEl;

    overlayEl = document.createElement('div');
    overlayEl.id = 'onboarding-overlay';
    overlayEl.className = 'onboarding-overlay hidden';
    overlayEl.setAttribute('aria-hidden', 'true');

    backdropEl = document.createElement('div');
    backdropEl.className = 'onboarding-backdrop-fallback';
    backdropEl.addEventListener('click', () => stopOnboardingTour(true));

    spotlightEl = document.createElement('div');
    spotlightEl.className = 'onboarding-spotlight';

    popoverEl = document.createElement('div');
    popoverEl.id = 'onboarding-popover';
    popoverEl.className = 'onboarding-popover';
    popoverEl.setAttribute('role', 'dialog');
    popoverEl.setAttribute('aria-modal', 'true');
    popoverEl.setAttribute('aria-labelledby', 'onboarding-title');
    popoverEl.setAttribute('aria-describedby', 'onboarding-body');
    popoverEl.tabIndex = -1;

    overlayEl.appendChild(backdropEl);
    overlayEl.appendChild(spotlightEl);
    overlayEl.appendChild(popoverEl);
    document.body.appendChild(overlayEl);
    return overlayEl;
}

function positionPopover(targetRect) {
    if (!popoverEl) return;
    const vw = window.innerWidth || 1024;
    const vh = window.innerHeight || 768;
    const popRect = popoverEl.getBoundingClientRect();
    const popW = popRect.width || Math.min(380, vw - 24);
    const popH = popRect.height || 230;

    if (!targetRect) {
        popoverEl.style.left = `${Math.max(VIEWPORT_MARGIN, (vw - popW) / 2)}px`;
        popoverEl.style.top = `${Math.max(VIEWPORT_MARGIN, (vh - popH) / 2)}px`;
        return;
    }

    const gap = 16;
    let top;
    let left;

    // Prefer right of sidebar elements, else below, else above, else centered
    const spaceRight = vw - (targetRect.right + SPOTLIGHT_PADDING);
    const spaceLeft = targetRect.left - SPOTLIGHT_PADDING;
    const spaceBelow = vh - (targetRect.bottom + SPOTLIGHT_PADDING);
    const spaceAbove = targetRect.top - SPOTLIGHT_PADDING;

    if (spaceBelow >= popH + gap) {
        top = targetRect.bottom + SPOTLIGHT_PADDING + gap;
        left = targetRect.left + (targetRect.width - popW) / 2;
    } else if (spaceRight >= popW + gap) {
        left = targetRect.right + SPOTLIGHT_PADDING + gap;
        top = targetRect.top + (targetRect.height - popH) / 2;
    } else if (spaceLeft >= popW + gap) {
        left = targetRect.left - SPOTLIGHT_PADDING - popW - gap;
        top = targetRect.top + (targetRect.height - popH) / 2;
    } else if (spaceAbove >= popH + gap) {
        top = targetRect.top - SPOTLIGHT_PADDING - popH - gap;
        left = targetRect.left + (targetRect.width - popW) / 2;
    } else {
        left = (vw - popW) / 2;
        top = (vh - popH) / 2;
    }

    left = Math.min(Math.max(VIEWPORT_MARGIN, left), Math.max(VIEWPORT_MARGIN, vw - popW - VIEWPORT_MARGIN));
    top = Math.min(Math.max(VIEWPORT_MARGIN, top), Math.max(VIEWPORT_MARGIN, vh - popH - VIEWPORT_MARGIN));

    popoverEl.style.left = `${Math.round(left)}px`;
    popoverEl.style.top = `${Math.round(top)}px`;
}

function updateSpotlightAndPopover() {
    if (!active || !overlayEl || !spotlightEl || !backdropEl) return;
    const step = TOUR_STEPS[currentStepIndex];
    const targetEl = resolveTarget(step);

    if (!targetEl) {
        spotlightEl.style.display = 'none';
        backdropEl.style.display = 'block';
        positionPopover(null);
        return;
    }

    const rect = targetEl.getBoundingClientRect();
    const hasBox = rect.width > 0 && rect.height > 0;
    if (!hasBox) {
        spotlightEl.style.display = 'none';
        backdropEl.style.display = 'block';
        positionPopover(null);
        return;
    }

    backdropEl.style.display = 'none';
    spotlightEl.style.display = 'block';
    spotlightEl.style.top = `${Math.round(rect.top - SPOTLIGHT_PADDING)}px`;
    spotlightEl.style.left = `${Math.round(rect.left - SPOTLIGHT_PADDING)}px`;
    spotlightEl.style.width = `${Math.round(rect.width + SPOTLIGHT_PADDING * 2)}px`;
    spotlightEl.style.height = `${Math.round(rect.height + SPOTLIGHT_PADDING * 2)}px`;
    positionPopover(rect);
}

function renderStep() {
    if (!popoverEl) return;
    const step = TOUR_STEPS[currentStepIndex];
    const isFirst = currentStepIndex === 0;
    const isLast = currentStepIndex === TOUR_STEPS.length - 1;

    const dotsHtml = TOUR_STEPS.map(
        (_, i) => `<span class="onboarding-dot${i === currentStepIndex ? ' active' : ''}" aria-hidden="true"></span>`
    ).join('');

    popoverEl.innerHTML = `
        <div class="onboarding-header">
            <span class="onboarding-step-badge">Step ${currentStepIndex + 1} of ${TOUR_STEPS.length}</span>
            <button type="button" class="onboarding-close-btn" id="onboarding-close-btn" aria-label="Close tour">&times;</button>
        </div>
        <h3 class="onboarding-title" id="onboarding-title">${step.title}</h3>
        <p class="onboarding-body" id="onboarding-body">${step.body}</p>
        <div class="onboarding-dots">${dotsHtml}</div>
        <div class="onboarding-footer">
            <button type="button" class="onboarding-btn onboarding-btn-skip" id="onboarding-skip-btn">Skip tour</button>
            <div class="onboarding-nav">
                ${isFirst ? '' : '<button type="button" class="onboarding-btn onboarding-btn-secondary" id="onboarding-prev-btn">Back</button>'}
                <button type="button" class="onboarding-btn onboarding-btn-primary" id="onboarding-next-btn">${isLast ? 'Finish' : 'Next'}</button>
            </div>
        </div>
    `;

    popoverEl.querySelector('#onboarding-close-btn')?.addEventListener('click', () => stopOnboardingTour(true));
    popoverEl.querySelector('#onboarding-skip-btn')?.addEventListener('click', () => stopOnboardingTour(true));
    popoverEl.querySelector('#onboarding-prev-btn')?.addEventListener('click', prevStep);
    popoverEl.querySelector('#onboarding-next-btn')?.addEventListener('click', () => {
        if (isLast) {
            stopOnboardingTour(true);
        } else {
            nextStep();
        }
    });

    const targetEl = resolveTarget(step);
    if (targetEl && typeof targetEl.scrollIntoView === 'function') {
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
    }

    updateSpotlightAndPopover();
    popoverEl.focus();
}

function handleKeydown(e) {
    if (!active) return;
    if (e.key === 'Escape') {
        e.preventDefault();
        stopOnboardingTour(true);
    } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        if (currentStepIndex >= TOUR_STEPS.length - 1) {
            stopOnboardingTour(true);
        } else {
            nextStep();
        }
    } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        prevStep();
    }
}

function handleReposition() {
    if (active) updateSpotlightAndPopover();
}

export function nextStep() {
    if (!active) return;
    if (currentStepIndex < TOUR_STEPS.length - 1) {
        currentStepIndex += 1;
        renderStep();
    }
}

export function prevStep() {
    if (!active) return;
    if (currentStepIndex > 0) {
        currentStepIndex -= 1;
        renderStep();
    }
}

export function startOnboardingTour(startIndex = 0) {
    ensureOverlay();
    previousFocusEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    currentStepIndex = Math.max(0, Math.min(startIndex, TOUR_STEPS.length - 1));
    active = true;
    overlayEl.classList.remove('hidden');
    overlayEl.setAttribute('aria-hidden', 'false');
    document.addEventListener('keydown', handleKeydown);
    window.addEventListener('resize', handleReposition);
    window.addEventListener('scroll', handleReposition, true);
    renderStep();
}

export function stopOnboardingTour(markDone = false) {
    if (!active) return;
    active = false;
    if (markDone) {
        safeSetStorage(ONBOARDING_DONE_KEY, '1');
    }
    if (overlayEl) {
        overlayEl.classList.add('hidden');
        overlayEl.setAttribute('aria-hidden', 'true');
    }
    document.removeEventListener('keydown', handleKeydown);
    window.removeEventListener('resize', handleReposition);
    window.removeEventListener('scroll', handleReposition, true);
    if (previousFocusEl && document.body.contains(previousFocusEl)) {
        previousFocusEl.focus();
    }
    previousFocusEl = null;
}

export function isOnboardingActive() {
    return active;
}

export function hasCompletedOnboarding() {
    return safeGetStorage(ONBOARDING_DONE_KEY) === '1';
}

export function initOnboarding() {
    const tourBtn = document.getElementById('topbar-tour-btn');
    if (tourBtn) {
        tourBtn.onclick = () => startOnboardingTour(0);
    }

    try {
        if (
            window.sessionStorage.getItem('jfg-start-tour-after-wizard') === '1' &&
            !hasCompletedOnboarding()
        ) {
            window.sessionStorage.removeItem('jfg-start-tour-after-wizard');
            startOnboardingTour(0);
        }
    } catch {
        // Ignore storage restrictions
    }
}
