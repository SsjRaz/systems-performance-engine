// A foreground HTTP service with a normal access log. The study does all profiling externally.
#include "catalog.hpp"
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cerrno>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    freight::Rates rates{};
    for (std::uint32_t i = 0; i < rates.size(); ++i) rates[i] = {i, 70U + i * 103U % 911U};
    std::vector<freight::Parcel> parcels;
    std::ifstream data("parcels.txt");
    freight::Parcel item{};
    while (data >> item.zone >> item.weight >> item.units) parcels.push_back(item);
    if (!data.eof() || parcels.empty()) return 1;

    int fd = socket(AF_INET, SOCK_STREAM, 0), reuse = 1;
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(static_cast<std::uint16_t>(std::stoi(argv[1])));
    if (setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)) != 0 ||
        bind(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0 || listen(fd, 8) != 0) return 1;
    for (;;) {
        int client = accept(fd, nullptr, nullptr);
        if (client < 0 && errno == EINTR) continue;
        if (client < 0) return 1;
        std::string request;
        while (request.find("\r\n\r\n") == std::string::npos && request.size() < 8192) {
            char buf[1024];
            auto n = recv(client, buf, sizeof(buf), 0);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) return 1;
            request.append(buf, static_cast<std::size_t>(n));
        }
        if (!request.starts_with("GET /quote HTTP/1.1\r\n")) return 1;
        auto cost = freight::quote(parcels, rates);
        auto body = "{\"parcels\":" + std::to_string(parcels.size()) + ",\"cents\":" + std::to_string(cost) + "}\n";
        auto response = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " +
            std::to_string(body.size()) + "\r\n\r\n" + body;
        std::size_t sent = 0;
        while (sent < response.size()) {
            auto n = send(client, response.data() + sent, response.size() - sent, MSG_NOSIGNAL);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) return 1;
            sent += static_cast<std::size_t>(n);
        }
        std::cout << "GET /quote 200" << std::endl;
        close(client);
    }
}
