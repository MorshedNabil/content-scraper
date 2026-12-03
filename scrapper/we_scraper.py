from scrapper import scrape_website

# To run the scraper and see the extracted name, email, and phone on one line:
result = scrape_website("https://www.eecs.mit.edu/role/faculty-cs/", max_pages=1, timeout=15)

print(f"Crawled {len(result.pages)} page(s) in {result.duration_ms} ms")

if result.contacts:
    for contact in result.contacts:
        name = contact.name or "N/A"
        email = contact.email or "N/A"
        phone = contact.phone or "N/A"
        print(f"Name: {name} | Email: {email} | Phone: {phone}")
else:
    print("No contacts found.")

if result.errors:
    print("Errors:", result.errors)
