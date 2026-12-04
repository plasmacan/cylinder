// Swagger UI (swagger-ui-5.34.1, with its license), on the API's OpenAPI document.
SwaggerUIBundle({ url: "/api/openapi.json", dom_id: "#swagger", deepLinking: true });

// Swagger UI puts the headings of its sections (h3) right under its title (h1). Each is told a level
// higher, so that the headings go down a level at a time, as screen readers expect.
new MutationObserver(() => {
    for (const heading of document.querySelectorAll("#swagger :is(h3, h4, h5, h6):not([aria-level])")) {
        heading.setAttribute("aria-level", Number(heading.tagName[1]) - 1);
    }
}).observe(document.getElementById("swagger"), { childList: true, subtree: true });
