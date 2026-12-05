package example;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;

@SpringBootApplication
@RestController
public class Orders {
    private final JdbcTemplate jdbc;
    private final String summarySql;

    public Orders(JdbcTemplate jdbc) throws IOException {
        this.jdbc = jdbc;
        summarySql = new ClassPathResource("summary.sql").getContentAsString(StandardCharsets.UTF_8);
    }

    @GetMapping("/ready")
    public Integer ready() {
        return jdbc.queryForObject("SELECT 1", Integer.class);
    }

    @GetMapping("/customers/{id}/summary")
    public Map<String, Object> summary(@PathVariable int id) {
        return jdbc.queryForMap(summarySql, id);
    }

    public static void main(String[] args) {
        SpringApplication.run(Orders.class, args);
    }
}
