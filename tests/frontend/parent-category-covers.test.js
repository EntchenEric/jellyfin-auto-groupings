// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from 'vitest';

const uploadCoverMock = vi.fn().mockResolvedValue({});
const saveConfigMock = vi.fn().mockResolvedValue({});

vi.mock('../../static/js/core/api.js', () => ({
    uploadCover: uploadCoverMock,
    saveConfig: saveConfigMock,
    apiPost: vi.fn().mockResolvedValue({}),
}));

const MODAL_HTML = `
  <div id="groups-list"></div>
  <span id="groups-count-badge"></span>
  <div id="global-sync-exclusions"></div>
  <div id="cover-generator-modal" class="modal" role="dialog" aria-hidden="true" style="display: none">
    <h2 id="cover-modal-title">Generate Cover (16:9)</h2>
    <div id="cover-level-bar" class="cover-level-bar" style="display: none"></div>
    <input type="text" id="cover-text">
    <select id="cover-theme">
      <option value="modern-dark">Dark</option>
      <option value="cyberpunk">Cyberpunk</option>
    </select>
    <select id="cover-border-style">
      <option value="none">None</option>
    </select>
    <input type="color" id="cover-border-color" value="#ffffff">
    <input type="color" id="cover-color-1" value="#4f46e5">
    <input type="color" id="cover-color-2" value="#9333ea">
    <canvas id="cover-canvas" width="1920" height="1080"></canvas>
    <button type="button" id="apply-cover-btn">Apply Cover</button>
    <button type="button" id="download-cover-btn">Download</button>
  </div>
`;

describe('Parent and intermediate category covers', () => {
    beforeEach(() => {
        vi.resetModules();
        uploadCoverMock.mockClear();
        saveConfigMock.mockClear();
        document.body.innerHTML = MODAL_HTML;

        const canvas = document.getElementById('cover-canvas');
        canvas.getContext = vi.fn().mockReturnValue(null);
        canvas.toDataURL = vi.fn().mockReturnValue('data:image/jpeg;base64,/9j/4AAQ');
    });

    it('splits multi-level paths and extracts unique ancestor categories', async () => {
        const { splitCategoryLevels, getAncestorCategories } = await import(
            '../../static/js/features/cover-generator.js'
        );

        expect(splitCategoryLevels('Genres/Filme/Action')).toEqual([
            'Genres',
            'Genres/Filme',
            'Genres/Filme/Action',
        ]);

        const ancestors = getAncestorCategories([
            { name: 'Genres/Filme/Action' },
            { name: 'Genres/Filme/Sci-Fi' },
            { name: 'Standalone' },
            { name: 'Box/Sub', create_as_collection: true },
        ]);
        expect(ancestors).toEqual(['Genres', 'Genres/Filme']);
    });

    it('renders Parent Category Covers section in groupings list for nested groups', async () => {
        const { state } = await import('../../static/js/core/state.js');
        const { renderGroups } = await import('../../static/js/features/groupings.js');

        state.currentConfig = {
            groups: [
                {
                    name: 'Genres/Filme/Action',
                    source_category: 'jellyfin',
                    source_type: 'genre',
                    source_value: 'Action',
                },
            ],
            category_covers: {},
        };

        renderGroups();

        const section = document.querySelector('.parent-covers-section');
        expect(section).not.toBeNull();
        const names = [...section.querySelectorAll('.parent-cover-name')].map(
            (el) => el.textContent,
        );
        expect(names).toEqual(['Genres', 'Genres/Filme']);
    });

    it('switches category levels inside Cover Generator and saves cover for intermediate folder', async () => {
        const { state } = await import('../../static/js/core/state.js');
        const { openCoverGenerator, applyCover } = await import(
            '../../static/js/features/cover-generator.js'
        );

        state.currentConfig = {
            groups: [
                {
                    name: 'Genres/Filme/Action',
                    source_category: 'jellyfin',
                    source_type: 'genre',
                    source_value: 'Action',
                },
            ],
            category_covers: {},
        };

        openCoverGenerator(0);

        const pills = [...document.querySelectorAll('.cover-level-pill')];
        expect(pills.map((p) => p.dataset.categoryPath)).toEqual([
            'Genres',
            'Genres/Filme',
            'Genres/Filme/Action',
        ]);
        expect(document.getElementById('cover-text').value).toBe('Action');

        // Click intermediate level "Genres/Filme"
        pills[1].click();
        expect(document.getElementById('cover-text').value).toBe('Filme');
        expect(document.getElementById('cover-modal-title').textContent).toContain(
            'Genres/Filme',
        );

        document.getElementById('cover-theme').value = 'cyberpunk';
        await applyCover();

        expect(uploadCoverMock).toHaveBeenCalledWith(
            'Genres/Filme',
            'data:image/jpeg;base64,/9j/4AAQ',
        );
        expect(saveConfigMock).toHaveBeenCalledTimes(1);
        expect(state.currentConfig.category_covers['Genres/Filme']).toMatchObject({
            cover_text: 'Filme',
            cover_theme: 'cyberpunk',
        });
    });
});
