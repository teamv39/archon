package com.v39a

import org.springframework.boot.autoconfigure.SpringBootApplication
import org.springframework.boot.runApplication

@SpringBootApplication
class ArchonCore

fun main(args: Array<String>) {
    runApplication<ArchonCore>(*args)
}
