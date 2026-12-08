package org.example.ddockertest;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class DdockertestApplication {


    public static void main(String[] args) {

        SpringApplication.run(DdockertestApplication.class, args);
        System.out.println("testing container started");
    }

}
