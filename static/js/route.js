// Destination pin, road route and a rough fare guide on the trip form's map.
function initRouteEstimate(opts) {
    var NOMINATIM = 'https://nominatim.openstreetmap.org';
    var OSRM = 'https://router.project-osrm.org/route/v1/driving/';
    var map = opts.map;
    var field = function (id) { return document.getElementById(id); };
    var destination = field('destination');
    var status = field('route_status');
    var layer = L.layerGroup().addTo(map);
    var requests = 0;
    var pending = false;

    function say(text, isError) {
        status.textContent = text;
        status.className = isError ? 'field-error' : 'hint';
    }

    function clear(message) {
        requests++;
        pending = false;
        layer.clearLayers();
        field('dest_lat').value = field('dest_lng').value = field('route_km').value = '';
        say(message || '');
    }

    function fareGuide(km) {
        var estimate = opts.fareBase + opts.farePerKm * km;
        var round5 = function (n) { return Math.max(5, Math.round(n / 5) * 5); };
        return '৳' + round5(estimate * 0.85) + '–' + round5(estimate * 1.15);
    }

    function drawRoute(from, to, request) {
        // Taps on the pin or the line must not reach the map, where they would move the pickup point.
        // Leaflet only stops a tap at a layer that listens for it, hence the empty click handlers.
        var swallow = function () {};
        L.circleMarker(to, { radius: 9, color: '#fff', weight: 3, fillColor: '#b42318', fillOpacity: 1,
                             bubblingMouseEvents: false }).bindTooltip('Destination').on('click', swallow).addTo(layer);
        return fetch(OSRM + from[1] + ',' + from[0] + ';' + to[1] + ',' + to[0] + '?overview=full&geometries=geojson')
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (request !== requests) return;
                pending = false;
                if (!data.routes || !data.routes.length) throw new Error('no route');
                var route = data.routes[0];
                var km = route.distance / 1000;
                var line = L.geoJSON(route.geometry, { style: { color: '#0c5a44', weight: 5, opacity: .8 }, bubblingMouseEvents: false })
                    .on('click', swallow).addTo(layer);
                map.invalidateSize();
                map.fitBounds(line.getBounds(), { padding: [30, 30], animate: false });
                field('route_km').value = km.toFixed(2);
                say('About ' + km.toFixed(1) + ' km, around ' + Math.max(1, Math.round(route.duration / 60)) +
                    ' minutes by road. Rough fare guide: ' + fareGuide(km) + '. Agree the fare with the rider.');
            });
    }

    function estimate() {
        var query = destination.value.trim();
        var from = [parseFloat(field('origin_lat').value), parseFloat(field('origin_lng').value)];
        if (!query) return say('Type the destination first.', true);
        if (isNaN(from[0]) || isNaN(from[1])) return say('Set the pickup point on the map first.', true);
        clear('Finding the route…');
        var request = requests;
        pending = true;
        fetch(NOMINATIM + '/search?format=json&countrycodes=bd&limit=1&q=' + encodeURIComponent(query))
            .then(function (r) { return r.json(); })
            .then(function (places) {
                if (request !== requests) return;
                if (!places.length) {
                    pending = false;
                    return say('Could not find that destination on the map. You can still log the trip without a route.', true);
                }
                var to = [parseFloat(places[0].lat), parseFloat(places[0].lon)];
                field('dest_lat').value = to[0];
                field('dest_lng').value = to[1];
                return drawRoute(from, to, request);
            })
            .catch(function () {
                if (request !== requests) return;
                pending = false;
                field('route_km').value = '';
                say('The route is not available right now. You can still log the trip.', true);
            });
    }

    field('route_btn').addEventListener('click', estimate);
    // The form came back from the server (a warning or an error) with a route already worked out: draw it again.
    (function restore() {
        var from = [parseFloat(field('origin_lat').value), parseFloat(field('origin_lng').value)];
        var to = [parseFloat(field('dest_lat').value), parseFloat(field('dest_lng').value)];
        if ([from[0], from[1], to[0], to[1]].some(isNaN)) return;
        pending = true;
        var request = requests;
        drawRoute(from, to, request).catch(function () {
            if (request !== requests) return;
            pending = false;
            say(field('route_km').value ? 'Route of about ' + parseFloat(field('route_km').value).toFixed(1) + ' km kept.' : '');
        });
    })();
    // A route for the old destination or pickup would be wrong, so drop it when either changes.
    // "pending" covers a lookup still on its way, so its late answer cannot attach to the edited trip.
    destination.addEventListener('input', function () { if (pending || field('dest_lat').value) clear(); });
    return { clear: function () { if (pending || field('dest_lat').value) clear('The pickup point changed. Press the button again for the route.'); } };
}
