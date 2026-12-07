// Map with search, tap-to-pick and "use my location". Shared by the trip and passenger pages.
function initPlacePicker(opts) {
    var NOMINATIM = 'https://nominatim.openstreetmap.org';
    var map = L.map(opts.mapId).setView([23.8103, 90.4125], 13);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '© OpenStreetMap contributors'
    }).addTo(map);

    var marker = null;
    var lookups = 0;
    var status = document.getElementById(opts.statusId);
    var searchInput = document.getElementById(opts.searchInputId);

    function say(text, isError) {
        status.textContent = text;
        status.className = isError ? 'field-error' : 'hint';
    }

    function place(lat, lng, instant) {
        if (marker) map.removeLayer(marker);
        marker = L.marker([lat, lng]).addTo(map);
        map.setView([lat, lng], 16, instant ? { animate: false } : undefined);
    }

    // The coordinates are saved at once, so the form still works if the address lookup fails.
    function pick(lat, lng, label) {
        var lookup = ++lookups;
        place(lat, lng);
        opts.onPick(lat, lng, label || lat.toFixed(5) + ', ' + lng.toFixed(5));
        if (label) return;
        fetch(NOMINATIM + '/reverse?format=json&lat=' + lat + '&lon=' + lng)
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (lookup === lookups && data && data.display_name) opts.onPick(lat, lng, data.display_name);
            })
            .catch(function () {});
    }

    function search() {
        var query = searchInput.value.trim();
        if (!query) return;
        say('Searching…');
        fetch(NOMINATIM + '/search?format=json&countrycodes=bd&limit=1&q=' + encodeURIComponent(query))
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (!data.length) return say('No place found for that search. Try a nearby landmark or tap the map.', true);
                pick(parseFloat(data[0].lat), parseFloat(data[0].lon), data[0].display_name);
                say('');
            })
            .catch(function () { say('Search is not available right now. Tap the map instead.', true); });
    }

    var LOCATION_ERRORS = {
        1: 'Location is blocked for this site. Allow it in your browser settings, or tap the map instead.',
        2: 'Your device could not work out its location. Turn on GPS, or tap the map instead.',
        3: 'Finding your location took too long. Try again, or tap the map instead.'
    };

    function locate() {
        if (!navigator.geolocation) {
            return say('This browser cannot share its location. Tap the map instead.', true);
        }
        var asked = lookups;
        say('Finding your location…');
        navigator.geolocation.getCurrentPosition(
            function (pos) {
                // A place chosen while waiting wins over the device location.
                if (asked !== lookups) return;
                pick(pos.coords.latitude, pos.coords.longitude);
                say('Location found. Tap the map if the pin is not in the right spot.');
            },
            function (err) {
                if (asked === lookups) say(LOCATION_ERRORS[err.code] || LOCATION_ERRORS[2], true);
            },
            { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
        );
    }

    map.on('click', function (e) { pick(e.latlng.lat, e.latlng.lng); say(''); });
    document.getElementById(opts.searchButtonId).addEventListener('click', search);
    document.getElementById(opts.locateButtonId).addEventListener('click', function () { locate(); });
    searchInput.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); search(); }
    });

    // No zoom animation here: a route redrawn on page load must not be overridden when it ends.
    if (opts.initial) place(opts.initial[0], opts.initial[1], true);
    return map;
}
