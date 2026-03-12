// Spatial Navigation Setup
// This file handles the setup and configuration of spatial navigation

document.addEventListener('DOMContentLoaded', () => {
    // Check if SpatialNavigation library is loaded
    if (typeof SpatialNavigation !== 'undefined') {
        console.log('Initializing spatial navigation...');
        
        // Initialize spatial navigation
        SpatialNavigation.init();
        
        SpatialNavigation.add('movieplayer', {
            selector: '.video-container .focusable',
            straightOnly: false,
            restrict: 'self-first',
        });

        // Define main content section (media items with focusable class)
        SpatialNavigation.add('main-content', {
            selector: '.media-item.focusable, .movie-details .focusable, .nextPrevNavigation .focusable, .episode-link.focusable',
            straightOnly: false,
            restrict: 'self-first',
            defaultElement: '.media-item.focusable:first-child'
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
            restrict: 'self-first'
        });
        
        // Define settings section
        /* SpatialNavigation.add('settings', {
            selector: '.settings-container .focusable',
            straightOnly: false,
            restrict: 'self-only'
        }); */
        
        // Make elements focusable
        SpatialNavigation.makeFocusable();
        
        // Set default section to main content
        SpatialNavigation.setDefaultSection('main-content');
        
        // Add smooth scrolling on focus
        document.addEventListener('sn:focused', (e) => {
            const element = e.target;
            
            // Smooth scroll to center the focused element
            if (element && element !== document.body) {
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
        
        // Handle Enter key activation
        document.addEventListener('sn:enter-down', (e) => {
            console.log('Enter key pressed on:', e.target, e.target.tagName);
            const element = e.target;
            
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
                // element.size="30";
            } else if(element.tagName === 'INPUT') {
                // For inputs, trigger focus
                element.blur();  // could be focus(), but 
            } else if (element.classList.contains('media-item') || element.tagName === 'SUMMARY') {
                // For media items, trigger click
                element.click();
            } else {
                console.log('Something else: ', element.tagName, element.className);
            }
        });
        
        // No auto-focus on load - user wants clean page load
        console.log('Spatial navigation initialized');
    } else {
        console.error('SpatialNavigation library not loaded');
    }
});
