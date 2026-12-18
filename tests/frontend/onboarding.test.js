import { describe, it, expect, beforeEach } from 'vitest';
import {
    TOUR_STEPS,
    initOnboarding,
    startOnboardingTour,
    stopOnboardingTour,
    isOnboardingActive,
    hasCompletedOnboarding,
} from '../../static/js/features/onboarding.js';

function setupDOM() {
    document.body.innerHTML = `
        <header id="topbar">
            <button type="button" id="topbar-tour-btn">Tour</button>
            <button type="button" id="topbar-sync-btn">Sync All</button>
        </header>
        <aside id="sidebar">
            <form id="config-form">
                <div class="checkbox-group">
                    <input type="checkbox" id="auto_create_libraries" />
                </div>
            </form>
            <section id="scheduler-card"></section>
        </aside>
        <main>
            <form id="group-form"></form>
        </main>
    `;
    window.localStorage.clear();
    window.sessionStorage.clear();
}

describe('interactive onboarding tour', () => {
    beforeEach(() => {
        stopOnboardingTour(false);
        setupDOM();
    });

    it('wires the topbar Tour button and opens step 1', () => {
        initOnboarding();
        const btn = document.getElementById('topbar-tour-btn');
        btn.click();

        expect(isOnboardingActive()).toBe(true);
        expect(document.getElementById('onboarding-title').textContent).toBe(TOUR_STEPS[0].title);
        expect(document.querySelector('.onboarding-step-badge').textContent).toBe(
            `Step 1 of ${TOUR_STEPS.length}`
        );
    });

    it('navigates forward, backward, and finishes the tour marking completion', () => {
        startOnboardingTour(0);

        for (let i = 0; i < TOUR_STEPS.length - 1; i += 1) {
            expect(document.getElementById('onboarding-title').textContent).toBe(TOUR_STEPS[i].title);
            document.getElementById('onboarding-next-btn').click();
        }

        expect(document.getElementById('onboarding-title').textContent).toBe(
            TOUR_STEPS[TOUR_STEPS.length - 1].title
        );
        expect(document.getElementById('onboarding-next-btn').textContent).toBe('Finish');

        // Step back once, then forward and finish
        document.getElementById('onboarding-prev-btn').click();
        expect(document.getElementById('onboarding-title').textContent).toBe(
            TOUR_STEPS[TOUR_STEPS.length - 2].title
        );

        document.getElementById('onboarding-next-btn').click();
        document.getElementById('onboarding-next-btn').click();

        expect(isOnboardingActive()).toBe(false);
        expect(hasCompletedOnboarding()).toBe(true);
    });

    it('supports keyboard navigation (ArrowRight, ArrowLeft, Escape)', () => {
        startOnboardingTour(0);
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
        expect(document.getElementById('onboarding-title').textContent).toBe(TOUR_STEPS[1].title);

        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft' }));
        expect(document.getElementById('onboarding-title').textContent).toBe(TOUR_STEPS[0].title);

        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(isOnboardingActive()).toBe(false);
        expect(hasCompletedOnboarding()).toBe(true);
    });

    it('auto-starts once after setup wizard completion', () => {
        window.sessionStorage.setItem('jfg-start-tour-after-wizard', '1');
        initOnboarding();

        expect(isOnboardingActive()).toBe(true);
        expect(window.sessionStorage.getItem('jfg-start-tour-after-wizard')).toBeNull();
    });
});
