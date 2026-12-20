// Replay the disposable server's TXT keys using macOS's local-only Bonjour
// interface. The Apple client must resolve the queue and read capabilities
// directly, without installing a PPD, saving a printer or sending a job.
#include <arpa/inet.h>
#include <cups/cups.h>
#include <dns_sd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Bonjour test failed: %s\n", #expr); exit(1); } } while (0)

static void record_ready(DNSServiceRef ref, DNSRecordRef record,
                         DNSServiceFlags flags, DNSServiceErrorType error, void *ctx) {
    CHECK(!error);
}

static void service_ready(DNSServiceRef ref, DNSServiceFlags flags, DNSServiceErrorType error,
                          const char *name, const char *type, const char *domain, void *ctx) {
    CHECK(!error);
}

static cups_dest_t *found;

static int select_test(void *name, unsigned flags, cups_dest_t *dest) {
    if ((flags & CUPS_DEST_FLAGS_REMOVED) || strcmp(dest->name, name))
        return 1;
    CHECK(cupsCopyDest(dest, 0, &found));
    return 0;
}

int main(int argc, char **argv) {
    CHECK(argc == 4);
    alarm(45);
    const char *name = argv[1], *expected_path = argv[3];
    int port = atoi(argv[2]);
    CHECK(port > 0 && port <= 65535);
    char host[128];
    CHECK(snprintf(host, sizeof(host), "%s.local.", name) < sizeof(host));

    TXTRecordRef txt;
    TXTRecordCreate(&txt, 0, NULL);
    char line[512];
    while (fgets(line, sizeof(line), stdin)) {
        line[strcspn(line, "\n")] = '\0';
        char *value = strchr(line, '=');
        CHECK(value && strlen(value + 1) <= 255);
        *value++ = '\0';
        CHECK(!TXTRecordSetValue(&txt, line, strlen(value), value));
    }

    const uint32_t local = kDNSServiceInterfaceIndexLocalOnly;
    DNSServiceRef address, service;
    DNSRecordRef record;
    struct in_addr loopback = { .s_addr = htonl(INADDR_LOOPBACK) };
    CHECK(!DNSServiceCreateConnection(&address));
    CHECK(!DNSServiceRegisterRecord(address, &record, kDNSServiceFlagsUnique, local, host,
        kDNSServiceType_A, kDNSServiceClass_IN, sizeof(loopback), &loopback, 60, record_ready, NULL));
    CHECK(!DNSServiceProcessResult(address));
    CHECK(!DNSServiceRegister(&service, kDNSServiceFlagsNoAutoRename, local, name,
        "_ipp._tcp,_print,_universal", "local.", host, htons(port),
        TXTRecordGetLength(&txt), TXTRecordGetBytesPtr(&txt), service_ready, NULL));
    CHECK(!DNSServiceProcessResult(service));
    TXTRecordDeallocate(&txt);

    cupsEnumDests(CUPS_DEST_FLAGS_NONE, 6000, NULL, 0, 0, select_test, argv[1]);
    CHECK(found);
    char resource[1024];
    http_t *http = cupsConnectDest(found, CUPS_DEST_FLAGS_DEVICE, 8000, NULL,
                                   resource, sizeof(resource), NULL, NULL);
    CHECK(http);
    // The printer-type TXT key makes macOS append ?snmp=false, which CUPS
    // interprets as part of the queue name and rejects with not-found.
    CHECK(!strcmp(resource, expected_path));
    cups_dinfo_t *info = cupsCopyDestInfo(http, found);
    CHECK(info);
    CHECK(cupsCheckDestSupported(http, found, info, "document-format", "image/urf"));
    CHECK(cupsCheckDestSupported(http, found, info, "document-format", "application/pdf"));
    CHECK(cupsCheckDestSupported(http, found, info, "print-color-mode", "monochrome"));
    cups_size_t page;
    CHECK(cupsGetDestMediaByName(http, found, info, "iso_a4_210x297mm", CUPS_MEDIA_FLAGS_EXACT, &page));
    CHECK(page.width == 21000 && page.length == 29700);
    puts("macOS Bonjour discovery and driverless A4, grayscale, Apple Raster and PDF passed.");
    cupsFreeDestInfo(info);
    httpClose(http);
    cupsFreeDests(1, found);
    DNSServiceRefDeallocate(service);
    DNSServiceRefDeallocate(address);
    return 0;
}
