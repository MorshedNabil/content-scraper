from scrapper import scrape_website

# To run the scraper and see the extracted emails and phone numbers,
# you can use the following code snippet:
result = scrape_website("https://nabil-morshed.vercel.app/", max_pages=5, timeout=10)

print(f"Crawled {len(result.pages)} page(s) in {result.duration_ms} ms")

if result.emails:
    for email in result.emails:
        print("Email:", email.value, "from", email.sources)
else:
    print("No emails found.")

if result.phones:
    for phone in result.phones:
        print("Phone:", phone.value, "from", phone.sources)
else:
    print("No phone numbers found.")

if result.errors:
    print("Errors:", result.errors)
