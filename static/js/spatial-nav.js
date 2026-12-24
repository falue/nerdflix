// Spatial Navigation Setup
// This file handles the setup and configuration of spatial navigation

document.addEventListener('DOMContentLoaded', () => {
    // Check if SpatialNavigation library is loaded
    if (typeof SpatialNavigation !== 'undefined') {
        console.log('Initializing spatial navigation...');
        
        // Initialize spatial navigation
        SpatialNavigation.init();

        // Global filter: skip any element that isn't actually visible.
        // This covers closed <details> children, hidden settings popover,
        // display:none / visibility:hidden, zero-size elements, etc.
        SpatialNavigation.set({
            navigableFilter: function (elem) {
                if (!elem) return false;
                if (typeof elem.checkVisibility === 'function') {
                    return elem.checkVisibility({
                        contentVisibilityAuto: true,
                        opacityProperty: false,
                        visibilityProperty: true
                    });
                }
                // Fallback: offsetParent is null when display:none on self/ancestor.
                // position:fixed elements have null offsetParent but are visible,
                // so require either an offsetParent or a non-empty client rect.
                if (elem.offsetParent !== null) return true;
                return elem.getClientRects().length > 0;
            }
        });

        SpatialNavigation.add('nerdflix', {
            selector: '.video-container .focusable',
            straightOnly: false,
            restrict: 'self-first',
        });

        // Define main content section (media items with focusable class)
        SpatialNavigation.add('main-content', {
            selector: '.media-item.focusable, .movie-details .focusable, .nextPrevNavigation .focusable, .episode-link.focusable, .similar-list .focusable',
            straightOnly: false,
            restrict: 'self-first',
        });
        
        // Define filters section (all focusable elements in filter area)
        // ignore the .filters.letter elements
        SpatialNavigation.add('filters', {
            selector: '.filters .focusable:not(.letter), .search-section .focusable:not(.letter)',
            straightOnly: false,
            restrict: 'self-first'
        });

        // Add leters section
        SpatialNavigation.add('filters-letters', {
            selector: '.filters .focusable.letter',
            straightOnly: false,
            restrict: 'self-first'
        });
        
        // Define navigation section
        SpatialNavigation.add('navigation', {
            selector: 'header .focusable, .settings-container .focusable',
            straightOnly: false,
            restrict: 'self-first',
        });
        
        // Dialogs keep the focus (a dropdown keeps its own arrow keys)
        SpatialNavigation.add('dialog', {
            selector: '.nf-modal .focusable:not(select)',
            straightOnly: false,
            restrict: 'self-only',
        });
        
        // Make elements focusable
        SpatialNavigation.makeFocusable();
        
        // Set default section to main content
        SpatialNavigation.setDefaultSection('navigation');
        
        // Add smooth scrolling on focus
        document.addEventListener('sn:focused', (e) => {
            const element = e.target;
            
            // Smooth scroll to center the focused element
            if (element && element !== document.body) {
                // console.log("currentlly focused element: ", element);
                element.scrollIntoView({
                    behavior: 'smooth',
                    block: 'center',
                    inline: 'nearest'
                });
                
                // Add opacity effect for filters.letters when button is focused
                const filtersLetters = element.closest('.filters.letters');
                if (filtersLetters) {
                    filtersLetters.style.opacity = '1';
                }
            }
        });
        
        // Remove opacity effect when focus leaves filters.letters
        document.addEventListener('sn:unfocused', (e) => {
            const element = e.target;
            const filtersLetters = element.closest('.filters.letters');
            if (filtersLetters) {
                filtersLetters.style.opacity = '';
            }
        });
        
        // Activate whatever currently holds focus. Shared by Enter
        // (sn:enter-down) and Space so both keys behave identically.
        function activateElement(element) {
            if (!element) return;

            if (element.tagName === 'A' && element.href) {
                console.log('Activating link:', element.href);
                // Activate links
                window.location.href = element.href;
            } else if (element.tagName === 'BUTTON') {
                console.log('Activating button');
                // Activate buttons - call onclick function directly
                const onclick = element.getAttribute('onclick');
                if (onclick) {
                    console.log("Using onclick attribute:", onclick);
                    // Extract function name from onclick attribute
                    const functionName = onclick.match(/^function\s+(\w+)\(/)?.[1];
                    if (functionName && typeof window[functionName] === 'function') {
                        window[functionName]();
                    }
                } else {
                    console.log("No onclick attribute, clicking directly");
                    element.click();
                }
            } else if (element.tagName === 'SELECT') {
                console.log('Activating SELECT');
                // send a space command to the element
                console.log("doesnt work to open :(");
            } else if(element.tagName === 'INPUT') {
                // Check if it's our search input
                if(element.id === 'search-input') {
                    // Handle search input specifically
                    const searchValue = element.value.trim();
                    if(searchValue) {
                        window.location.href = `/index.html?q=${encodeURIComponent(searchValue)}`;
                    }
                } else {
                    // For other inputs, trigger focus
                    element.blur();  // Good for tv
                }
            } else if (element.tagName === 'SUMMARY') {
                // For summary elements, trigger open
                console.log("open?");
                element.open="true";
            } else if (element.classList.contains('media-item')) {
                // For media items on main index, trigger a click
                element.click();
            } else if (element.classList.contains('allWebPlayer-container')) {
                console.log("enter on main video");
                const video = element.querySelector('video.allWebPlayer');
                if (window.AllWebPlayer && video) {
                    window.AllWebPlayer.toggleFullscreen(video);
                    window.AllWebPlayer.togglePlayPause(video);
                }
            } else {
                console.log('Something else: ', element, element.tagName, element.className);
            }
        }

        // Handle Enter key activation
        document.addEventListener('sn:enter-down', (e) => {
            if (e.target.closest('.nf-modal')) return;  // the browser's own Enter does it
            console.log('Enter key pressed on:', e.target, e.target.tagName);
            activateElement(e.target);
        });

        // Elements the browser already does something sensible with on space:
        // buttons click, summaries toggle, form fields type/open. We must not
        // hijack those.
        const NATIVE_SPACE_TAGS = ['INPUT', 'TEXTAREA', 'SELECT', 'OPTION', 'BUTTON', 'SUMMARY', 'LABEL'];

        // Handle Space key activation. The remaining focusable elements are
        // <a>s and <div>s (media items), which the browser doesn't activate on
        // space — it scrolls the page instead — so we activate them ourselves,
        // through the same path as Enter. Space stays with the video player
        // when the player is focused, when nothing is focused, or while the
        // video is playing: keyboard.js turns those into play/pause.
        document.addEventListener('keydown', (e) => {
            if (e.code !== 'Space' && e.key !== ' ') return;
            if (e.ctrlKey || e.altKey || e.shiftKey || e.metaKey) return;

            const element = document.activeElement;
            if (!element || element === document.body) return;
            if (NATIVE_SPACE_TAGS.includes(element.tagName) || element.isContentEditable) return;

            const video = document.querySelector('video.allWebPlayer');
            if (video) {
                const container = video.closest('.allWebPlayer-container') || video.parentElement;
                if (element === video || (container && (element === container || container.contains(element)))) return;
                if (!video.paused) return;
            }

            e.preventDefault();
            activateElement(element);
        });

        // No auto-focus on load - user wants clean page load
        console.log('Spatial navigation initialized');
    } else {
        console.error('SpatialNavigation library not loaded');
    }
});
