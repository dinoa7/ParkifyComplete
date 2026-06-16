//google maps bootstrap loader
(g=>{var h,a,k,p="The Google Maps JavaScript API",c="google",l="importLibrary",q="__ib__",m=document,b=window;b=b[c]||(b[c]={});var d=b.maps||(b.maps={}),r=new Set,e=new URLSearchParams,u=()=>h||(h=new Promise(async(f,n)=>{await (a=m.createElement("script"));e.set("libraries",[...r]+"");for(k in g)e.set(k.replace(/[A-Z]/g,t=>"_"+t[0].toLowerCase()),g[k]);e.set("callback",c+".maps."+q);a.src=`https://maps.${c}apis.com/maps/api/js?`+e;d[q]=f;a.onerror=()=>h=n(Error(p+" could not load."));a.nonce=m.querySelector("script[nonce]")?.nonce||"";m.head.append(a)}));d[l]?console.warn(p+" only loads once. Ignoring:",g):d[l]=(f,...n)=>r.add(f)&&u().then(()=>d[l](f,...n))})({
    key: MAPS_API_KEY,
    v: "weekly",
  });

let map;

//loads the map centered on the unlv campus area
async function getMap() {
    const mapEl = document.getElementsByClassName("map")[0];

    try {
        const position = { lat: 36.1077863, lng: -115.1453609 };

        const { Map } = await google.maps.importLibrary("maps");
        const { AdvancedMarkerElement } = await google.maps.importLibrary("marker");

        map = new Map(mapEl, {
            zoom: 15.7,
            center: position,
            mapId: 'deb598f8aa025a7f',
        });

        //one marker per tracked garage
        const markers = [
            { position: { lat: 36.1112, lng: -115.1401 }, title: "Cottage Grove Parking Garage", address: "1067 Cottage Grove Ave, Las Vegas, NV 89119" },
            { position: { lat: 36.103, lng: -115.1431 }, title: "Tropicana Parking Garage", address: "12 Wilbur St, Las Vegas, NV 89119" },
            { position: { lat: 36.10342, lng: -115.136193 }, title: "University Gateway Parking Garage", address: "1280 Dorothy Ave, Las Vegas, NV 89119" }
        ];

        //tracks the open info window so we can close it before opening another
        let info;

        markers.forEach(marker => {
            const mark = new AdvancedMarkerElement({
                position: marker.position,
                map: map,
                title: marker.title,
            });

            mark.element.title = marker.title;
            mark.element.style.cursor = "pointer";

            //clicking a marker opens a popup and zooms in
            mark.addListener("click", () => {
                const googleMapsLink = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(marker.address)}`;

                if (info) info.close();

                info = new google.maps.InfoWindow({
                    content: `
                    <div style="width: 280px; padding: 2px; margin: 0;">
                    <h2 style="font-size: 20px;">${marker.title}</h2>
                    <hr/>
                    <p><a href="${googleMapsLink}" target="_blank">${marker.address}</a></p>
                    </div>
                    `
                });
                info.open(map, mark);
                map.setZoom(18);
                map.setCenter(mark.position);
            });
        });
    } catch (err) {
        //show a fallback message if the api key is missing or invalid
        console.error("Google Maps failed to load:", err);
        mapEl.innerHTML = `
            <div style="height:100%;display:flex;align-items:center;justify-content:center;background:#f1f5f9;border-radius:16px;flex-direction:column;gap:12px;color:#475569;padding:24px;text-align:center;">
                <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="#94a3b8" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7z"/>
                    <circle cx="12" cy="9" r="2.5"/>
                    <line x1="12" y1="17" x2="12" y2="19"/>
                    <line x1="9" y1="21" x2="15" y2="21"/>
                </svg>
                <p style="font-size:15px;font-weight:600;margin:0;">Map unavailable</p>
                <p style="font-size:12px;margin:0;max-width:240px;line-height:1.6;">
                    Verify your API key in <code style="background:#e2e8f0;padding:1px 5px;border-radius:4px;">config.js</code>, ensure the
                    <strong>Maps JavaScript API</strong> is enabled in Google Cloud Console,
                    and that billing is active on the project.
                </p>
            </div>
        `;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    getMap();

    //order matches the .garage-info cards in the html
    const garages = [
        { totalSpots: 2031, spotsTaken: 540 },  // cottage grove parking garage
        { totalSpots: 1752, spotsTaken: 960 },   // tropicana parking garage
        { totalSpots: 534,  spotsTaken: 43 }     // university gateway parking garage
    ];

    document.querySelectorAll('.garage-info').forEach((garageInfo, index) => {
        const { totalSpots, spotsTaken } = garages[index];
        const spotsAvailable = totalSpots - spotsTaken;
        const occupancy = Math.round((spotsTaken / totalSpots) * 100);

        //update available spots count
        garageInfo.querySelector('.spots-number').textContent = spotsAvailable.toLocaleString();

        //update capacity percentage text
        garageInfo.querySelector('.percentRemainder').textContent = `${occupancy}% Capacity`;

        //set progress bar fill level
        const progressEl = garageInfo.querySelector('progress');
        progressEl.value = occupancy;

        //set badge, progress bar, and spots color based on occupancy
        const badge = garageInfo.querySelector('.status-badge');
        const spotsNumberEl = garageInfo.querySelector('.spots-number');

        if (occupancy < 50) {
            progressEl.className = 'progress-green';
            badge.textContent = 'Low Traffic';
            badge.className = 'status-badge status-low';
            spotsNumberEl.style.color = '#16a34a';
        } else if (occupancy < 70) {
            progressEl.className = 'progress-orange';
            badge.textContent = 'Medium Traffic';
            badge.className = 'status-badge status-medium';
            spotsNumberEl.style.color = '#a16207';
        } else {
            progressEl.className = 'progress-red';
            badge.textContent = 'High Traffic';
            badge.className = 'status-badge status-high';
            spotsNumberEl.style.color = '#dc2626';
        }
    });
});
